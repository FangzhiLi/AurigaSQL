// How the desktop app is packed. Run `python backend/packaging/prepare.py` first; see backend/packaging/README.md.
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const RESOURCES = path.join(__dirname, "electron-resources");
// A file on a GitHub release must be under 2 GB.
const MAX_INSTALLER_BYTES = 1.9e9;

// The exact code in the package, shown in the app's About window.
const git = (...args) => execFileSync("git", args, { cwd: __dirname, encoding: "utf8" }).trim();
const commit = git("rev-parse", "--short=10", "HEAD") + (git("status", "--porcelain", "--untracked-files=no") ? "+changes" : "");

// With a Developer ID certificate (CSC_LINK) the Mac app is signed and notarized. Without one it gets
// a signature that only says the files are unchanged, and the person must allow the app once.
const signed = Boolean(process.env.CSC_LINK);

/** Nothing private may ship, whatever is lying around on the computer that builds it. */
function refusePrivateFiles(folder) {
  for (const entry of fs.readdirSync(folder, { withFileTypes: true, recursive: true })) {
    const file = path.join(entry.parentPath, entry.name);
    const isPrivate = /^\.env|\.(p12|pfx)$/i.test(entry.name)
      || (/\.(pem|key)$/i.test(entry.name) && fs.readFileSync(file, "utf8").includes("PRIVATE KEY"));
    if (isPrivate) throw new Error(`Refusing to pack ${file}`);
  }
}

module.exports = {
  appId: "com.aurigasql.app",
  productName: "AurigaSQL",
  directories: { output: "release" },
  extraMetadata: {
    name: "aurigasql",
    description: "Ask questions about your databases in plain language",
    homepage: "https://github.com/wmd3i/AurigaSQL",
    author: "AurigaSQL",
    desktopName: "aurigasql.desktop", // ties the window to its icon in the Linux dock
    dependencies: {},
    commit,
  },
  npmRebuild: false,
  publish: null,
  // The frontend is not in here: the backend serves it, like on a server.
  files: ["electron/**/*", "!electron/assets/linux", "package.json", "!node_modules/**/*"],
  extraResources: [
    { from: "../LICENSE", to: "LICENSE" },
    { from: "../NOTICE", to: "NOTICE" },
    { from: "../datasets/demo", to: "datasets/demo", filter: ["**/*", "!**/.DS_Store"] },
    { from: "dist", to: "frontend" },
    { from: "electron-resources/backend", to: "backend" },
    { from: "electron-resources/llama.cpp", to: "llama.cpp" },
    { from: "electron-resources/models", to: "models" },
  ],
  artifactName: "${productName}-${version}-${os}-${arch}.${ext}",

  beforePack: () => {
    for (const needed of ["backend", "llama.cpp", "models", "../dist/index.html"]) {
      if (!fs.existsSync(path.join(RESOURCES, needed))) throw new Error(`Missing ${needed}; see backend/packaging/README.md`);
    }
  },
  afterPack: ({ appOutDir }) => refusePrivateFiles(appOutDir),
  afterAllArtifactBuild: ({ artifactPaths }) => {
    for (const file of artifactPaths) {
      if (fs.statSync(file).size > MAX_INSTALLER_BYTES) throw new Error(`${file} is too big for a GitHub release`);
    }
    return [];
  },

  mac: {
    target: ["dmg"],
    category: "public.app-category.developer-tools",
    icon: "electron/assets/icon-mac.png",
    minimumSystemVersion: "13.3", // from llama.cpp
    identity: signed ? undefined : "-",
    hardenedRuntime: signed,
    notarize: signed,
    gatekeeperAssess: false,
    entitlements: "electron/entitlements.mac.plist",
    entitlementsInherit: "electron/entitlements.mac.plist",
  },
  win: { target: ["nsis"], icon: "electron/assets/icon.png" },
  nsis: {
    oneClick: false,
    perMachine: false, // no administrator needed
    allowToChangeInstallationDirectory: true,
    deleteAppDataOnUninstall: false,
  },
  linux: {
    target: ["AppImage", "deb"],
    executableName: "aurigasql",
    category: "Development",
    icon: "electron/assets/linux",
    syncDesktopName: true,
    maintainer: "AurigaSQL <noreply@users.noreply.github.com>",
    synopsis: "Ask questions about your databases in plain language",
  },
  deb: {
    compression: "gz", // the model doesn't shrink, and xz takes minutes to find that out
    // electron-builder's own list, what it forgets for the window, and OpenSSL 3 for llama.cpp.
    depends: [
      "libgtk-3-0", "libnotify4", "libnss3", "libxss1", "libxtst6", "xdg-utils", "libatspi2.0-0", "libuuid1", "libsecret-1-0",
      "libgbm1", "libasound2t64 | libasound2", "libssl3t64 | libssl3",
    ],
  },
  toolsets: { appimage: "1.0.3" }, // runs without libfuse2, which Ubuntu no longer installs
};
