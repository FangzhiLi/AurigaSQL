/** The backend adds this tag to a page it serves itself; the API is then at the page's own address. */
const tag = typeof document === "undefined" ? null : document.querySelector('meta[name="aurigasql-server"]');

export const SHARED_SERVER = tag !== null;
/** The installed app: that server is this very computer, so nothing is far away. */
export const DESKTOP_APP = tag?.getAttribute("content") === "desktop";
