import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, Response

from shared import chat_store
from shared.chat_store import StateKey
from shared.users import User, current_user

router = APIRouter(prefix="/workspace", tags=["workspace"])

MAX_ITEM_BYTES = 20 * 1024 * 1024
ItemId = Annotated[str, Path(min_length=1, max_length=128)]


def _user() -> User:
    user = current_user()
    if user is None:
        raise HTTPException(409, "Chats are kept in this browser, not on the server.")
    return user


async def _json_object(request: Request) -> str:
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_ITEM_BYTES:
            raise HTTPException(413, "This chat is too large to save.")
        chunks.append(chunk)
    try:
        text = b"".join(chunks).decode("utf-8")
        if isinstance(json.loads(text), dict):
            return text
    except (ValueError, RecursionError):
        pass
    raise HTTPException(400, "Expected a JSON object.")


def _object(items: dict[str, str]) -> str:
    return "{" + ",".join(f"{json.dumps(key)}:{body}" for key, body in items.items()) + "}"


@router.get("")
async def load() -> Response:
    chats, layouts, state = await asyncio.to_thread(chat_store.load_workspace, _user())
    body = f'{{"chats":[{",".join(chats)}],"layouts":{_object(layouts)},"state":{_object(state)}}}'
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})


@router.put("/chats/{chat_id}")
async def save_chat(request: Request, chat_id: ItemId) -> dict:
    user = _user()
    await asyncio.to_thread(chat_store.save_chat, user, chat_id, await _json_object(request))
    return {"status": "ok"}


@router.delete("/chats/{chat_id}")
async def delete_chat(chat_id: ItemId) -> dict:
    await asyncio.to_thread(chat_store.delete_chat, _user(), chat_id)
    return {"status": "ok"}


@router.put("/layouts/{canvas_id}")
async def save_layout(request: Request, canvas_id: ItemId) -> dict:
    user = _user()
    await asyncio.to_thread(chat_store.save_layout, user, canvas_id, await _json_object(request))
    return {"status": "ok"}


@router.delete("/layouts/{canvas_id}")
async def delete_layout(canvas_id: ItemId) -> dict:
    await asyncio.to_thread(chat_store.delete_layout, _user(), canvas_id)
    return {"status": "ok"}


@router.put("/state/{key}")
async def save_state(request: Request, key: StateKey) -> dict:
    user = _user()
    await asyncio.to_thread(chat_store.save_state, user, key, await _json_object(request))
    return {"status": "ok"}
