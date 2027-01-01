/**
 * Shared log filtering utilities used across LiveLogDrawer and SessionsPage.
 */
export const NOISY_TRANSPORT_LOGGER_RE =
  /^(?:websockets(?:\.|$)|cdp_use(?:\.|$)|httpx(?:\.|$)|httpcore(?:\.|$)|urllib3(?:\.|$))/i;

export function isTransportNoiseLogger(logger?: string | null): boolean {
  if (!logger) return false;
  return NOISY_TRANSPORT_LOGGER_RE.test(logger.trim());
}
