import { splitErrorCode } from "../lib/errorCode";

/** An error message; a trailing status code is shown small and faint, for troubleshooting. */
export function ErrorText({ text }: { text: string }) {
  const { text: message, code } = splitErrorCode(text);
  return (
    <>
      {message}
      {code && <span className="ml-1.5 whitespace-nowrap text-[10px] text-danger/50">Error {code}</span>}
    </>
  );
}
