import { withErrorCode } from "../lib/errorCode";

/** A request that failed before the backend could answer it: no response, a timeout, or a page
 *  from a proxy in front of the backend. The backend may still be working on the request. */
export type ConnectionError = Error & { status?: number; connectionFailure: true };

export const TOO_SLOW = "AurigaSQL took too long to respond. Please try again in a moment.";
export const UNREACHABLE = "Can't reach AurigaSQL right now. Check your internet connection and try again.";
export const SERVER_PROBLEM = "AurigaSQL ran into a problem. Please try again.";

/** Gateway statuses (Cloudflare's 52x included) that a proxy sends when the backend is slow or down. */
export function connectionMessage(status: number): string {
  if (status === 504 || status === 524) return TOO_SLOW;
  if (status === 502 || status === 503 || (status >= 521 && status <= 523)) return UNREACHABLE;
  return SERVER_PROBLEM;
}

export function connectionError(message: string, status?: number): ConnectionError {
  const error = new Error(status ? withErrorCode(message, status) : message) as ConnectionError;
  if (status) error.status = status;
  error.connectionFailure = true;
  return error;
}

export function isConnectionError(error: unknown): error is ConnectionError {
  return error instanceof Error && (error as Partial<ConnectionError>).connectionFailure === true;
}
