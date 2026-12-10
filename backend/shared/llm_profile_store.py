from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, List, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from shared.config import CONFIG_DIR
from shared.users import User
from shared.ollama import is_ollama_cloud, normalize_ollama_base

logger = logging.getLogger(__name__)

PROFILE_PATH = CONFIG_DIR / "llm_profiles.json"
LOCK_PATH = CONFIG_DIR / "llm_profiles.lock"
# Ids of models a person added for themselves on a shared server, so they never match a shared one.
PERSONAL_PREFIX = "my-"
MASK_SENTINELS = {"****", "set", "__MASKED__", "Key already saved"}


def _address_key(provider: str, api_base: str) -> str:
    """A comparison key for an endpoint. Never send requests to it."""
    if provider == "ollama":
        return normalize_ollama_base(api_base)
    return (api_base or "").strip().rstrip("/").lower()


def _model_route(model: str) -> str:
    """The LiteLLM route a model string picks ("openai", "replicate", ...; "" when it has no prefix).

    Some routes send to a fixed host and ignore api_base, so the route matters as much as the endpoint.
    """
    model = (model or "").strip()
    return model.split("/", 1)[0].lower() if "/" in model else ""


def reusable_saved_key(
    profile: Optional[StoredProfile], provider: str, api_base: str, *, model: Optional[str] = None
) -> str:
    """The profile's saved key, but only for the provider, address and model route it was saved with.

    Anything else gets "", so a saved key never goes to an endpoint the user didn't save it for.
    `model=None` skips the route check; only for callers that send straight to api_base (the Ollama probe).
    """
    if (
        profile is not None
        and profile.provider == provider
        and _address_key(provider, profile.api_base) == _address_key(provider, api_base)
        and (model is None or _same_model_target(profile, model))
    ):
        return profile.api_key
    return ""


def _same_model_target(profile: StoredProfile, model: str) -> bool:
    if _model_route(profile.model) != _model_route(model):
        return False
    # Only OpenAI-compatible profiles accept any model string. With no endpoint and no prefix, LiteLLM guesses
    # the host from the name (claude-* -> Anthropic, command-* -> Cohere), so only the saved model is safe.
    if profile.provider == "other" and not profile.api_base.strip() and not _model_route(model):
        return profile.model.strip() == model.strip()
    return True


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class LlmProvider(str):
    pass


ProviderName = Literal["openai", "gemini", "zai", "anthropic", "minimax", "xai", "kimi", "ollama", "other"]
ProfileSource = Literal["user", "env"]


class StoredProfile(BaseModel):
    id: str
    label: str
    provider: ProviderName
    model: str
    api_key: str = ""
    api_base: str = ""
    enabled: bool = True
    source: ProfileSource = "user"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class ProfileFile(BaseModel):
    version: int = 1
    default_model_id: str = ""
    profiles: List[StoredProfile] = Field(default_factory=list)


class ProfileView(BaseModel):
    id: str
    label: str
    provider: ProviderName
    model: str
    api_base: str = ""
    enabled: bool = True
    available: bool = True
    source: ProfileSource = "user"
    read_only: bool = False
    api_key_masked: str = ""
    created_at: str = ""
    updated_at: str = ""


def _config_dir(owner: Optional[User]) -> Path:
    """`owner` is whose models these are: None for the app's own file (the shared one on a server)."""
    path = CONFIG_DIR if owner is None else owner.root / "config"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _profile_path(owner: Optional[User]) -> Path:
    return PROFILE_PATH if owner is None else _config_dir(owner) / PROFILE_PATH.name


def mask_api_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "set"
    return f"{key[:4]}...{key[-4:]}"


def _normalize_id(label: str, provider: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", f"{provider}-{label}".strip().lower()).strip("-")
    return base or f"{provider}-model"


@contextmanager
def _locked_file(owner: Optional[User]) -> Iterator[None]:
    with open(_config_dir(owner) / LOCK_PATH.name, "a+", encoding="utf-8") as lock_file:
        try:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass


def _atomic_write_text(path: Path, text: str) -> None:
    fd, tmp_path = tempfile.mkstemp(prefix=f"{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, path)
    finally:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass


def load_profile_file(owner: Optional[User] = None) -> ProfileFile:
    _config_dir(owner)
    path = _profile_path(owner)
    if not path.exists():
        return ProfileFile()
    try:
        raw = path.read_text(encoding="utf-8")
        payload = json.loads(raw)
        return ProfileFile.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        logger.warning("Invalid llm_profiles.json, falling back to empty config: %s", exc)
        return ProfileFile()


def save_profile_file(data: ProfileFile, owner: Optional[User] = None) -> None:
    with _locked_file(owner):
        _atomic_write_text(_profile_path(owner), json.dumps(data.model_dump(), indent=2, ensure_ascii=True) + "\n")


def list_user_profiles(owner: Optional[User] = None) -> List[StoredProfile]:
    return load_profile_file(owner).profiles


def _default_available(profile: StoredProfile) -> bool:
    if profile.provider == "ollama":
        return bool(profile.api_base) and (bool(profile.api_key) or not is_ollama_cloud(profile.api_base))
    return bool(profile.api_key) or (profile.provider == "other" and bool(profile.api_base))


def list_user_profile_views(availability_by_id: Optional[dict[str, bool]] = None) -> List[ProfileView]:
    availability_by_id = availability_by_id or {}
    return [
        ProfileView(
            id=profile.id,
            label=profile.label,
            provider=profile.provider,
            model=profile.model,
            api_base=profile.api_base,
            enabled=profile.enabled,
            available=availability_by_id.get(profile.id, _default_available(profile)),
            source=profile.source,
            read_only=False,
            api_key_masked=mask_api_key(profile.api_key),
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )
        for profile in load_profile_file().profiles
    ]


def get_user_profile(profile_id: str, owner: Optional[User] = None) -> Optional[StoredProfile]:
    for profile in load_profile_file(owner).profiles:
        if profile.id == profile_id:
            return profile
    return None


def create_profile(
    *,
    label: str,
    provider: ProviderName,
    model: str,
    api_key: str,
    api_base: str,
    enabled: bool,
    owner: Optional[User] = None,
) -> StoredProfile:
    base_id = _normalize_id(label, provider) if owner is None else PERSONAL_PREFIX + _normalize_id(label, provider)
    with _locked_file(owner):
        data = load_profile_file(owner)
        existing_ids = {profile.id for profile in data.profiles}
        profile_id = base_id
        suffix = 2
        while profile_id in existing_ids:
            profile_id = f"{base_id}-{suffix}"
            suffix += 1
        now = utc_now_iso()
        profile = StoredProfile(
            id=profile_id,
            label=label.strip(),
            provider=provider,
            model=model.strip(),
            api_key=api_key.strip(),
            api_base=api_base.strip(),
            enabled=enabled,
            source="user",
            created_at=now,
            updated_at=now,
        )
        data.profiles.append(profile)
        if not data.default_model_id and owner is None:  # a person without a choice uses the shared default
            data.default_model_id = profile.id
        _atomic_write_text(_profile_path(owner), json.dumps(data.model_dump(), indent=2, ensure_ascii=True) + "\n")
        return profile


def update_profile(
    profile_id: str,
    *,
    label: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    enabled: Optional[bool] = None,
    owner: Optional[User] = None,
) -> StoredProfile:
    with _locked_file(owner):
        data = load_profile_file(owner)
        for idx, current in enumerate(data.profiles):
            if current.id != profile_id:
                continue
            updated = current.model_copy(deep=True)
            if label is not None:
                updated.label = label.strip()
            if model is not None:
                updated.model = model.strip()
            if api_key is not None and api_key not in MASK_SENTINELS:
                updated.api_key = api_key.strip()
            if api_base is not None:
                updated.api_base = api_base.strip()
            if enabled is not None:
                updated.enabled = enabled
            updated.updated_at = utc_now_iso()
            data.profiles[idx] = updated
            _atomic_write_text(_profile_path(owner), json.dumps(data.model_dump(), indent=2, ensure_ascii=True) + "\n")
            return updated
    raise KeyError(profile_id)


def set_default_profile(profile_id: str, owner: Optional[User] = None) -> None:
    """Set the default; a person can choose one of their own models or a shared one."""
    with _locked_file(owner):
        data = load_profile_file(owner)
        choices = data.profiles if owner is None else data.profiles + load_profile_file().profiles
        if profile_id and any(profile.id == profile_id for profile in choices):
            data.default_model_id = profile_id
            _atomic_write_text(_profile_path(owner), json.dumps(data.model_dump(), indent=2, ensure_ascii=True) + "\n")
            return
    raise KeyError(profile_id)


def delete_profile(profile_id: str, owner: Optional[User] = None) -> None:
    with _locked_file(owner):
        data = load_profile_file(owner)
        profiles = [profile for profile in data.profiles if profile.id != profile_id]
        if len(profiles) == len(data.profiles):
            raise KeyError(profile_id)
        data.profiles = profiles
        if data.default_model_id == profile_id:
            data.default_model_id = profiles[0].id if profiles and owner is None else ""
        _atomic_write_text(_profile_path(owner), json.dumps(data.model_dump(), indent=2, ensure_ascii=True) + "\n")


def default_model_id_from_store(owner: Optional[User] = None) -> str:
    return load_profile_file(owner).default_model_id
