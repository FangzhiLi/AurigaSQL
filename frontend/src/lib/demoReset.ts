/** Whether the UI offers Reset for changed demo databases (the sidebar button, its change count and the
 *  confirm card's pointer to it). Off unless built with VITE_SHOW_DEMO_RESET=true; the reset endpoint
 *  works either way. */
export function showDemoReset(): boolean {
  return import.meta.env.VITE_SHOW_DEMO_RESET === "true";
}
