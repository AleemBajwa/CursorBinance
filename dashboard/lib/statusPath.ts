import path from "path";

/** Path to bot/status.json (override with STATUS_FILE env on server). */
export function getStatusFilePath(): string {
  if (process.env.STATUS_FILE) {
    return process.env.STATUS_FILE;
  }
  return path.resolve(process.cwd(), "..", "bot", "status.json");
}
