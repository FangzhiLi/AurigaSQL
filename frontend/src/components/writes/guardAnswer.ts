/** Runs a card's answer and turns a failure into a one-line message (null on success), so a
 *  rejected request never becomes an unhandled promise rejection. */
export async function guardAnswer(run: () => void | Promise<void>): Promise<string | null> {
  try {
    await run();
    return null;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return message.split("\n")[0]?.trim() || "Something went wrong";
  }
}
