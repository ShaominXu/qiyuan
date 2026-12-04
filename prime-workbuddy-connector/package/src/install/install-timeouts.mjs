// Installer/connection detection budgets. Each detection can wait 120 seconds;
// a download step can contain multiple requests and keeps a larger total budget.
export const DETECTION_TIMEOUT_MS = 120_000;
export const UV_HTTP_TIMEOUT_SECONDS = 120;
export const DOWNLOAD_STEP_TIMEOUT_MS = 600_000;
