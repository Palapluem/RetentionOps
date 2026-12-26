import { execFileSync } from "node:child_process";
import { mkdirSync, rmSync } from "node:fs";
import { resolve } from "node:path";
import type { FullConfig } from "@playwright/test";

export default function setup({ metadata }: FullConfig) {
  const root = resolve(process.cwd(), "../..");
  const dataRoot = metadata.dataRoot;
  // Own a fresh directory or fail: never reuse or clean a developer's data root.
  mkdirSync(dataRoot, { mode: 0o700 });
  const cleanup = () => rmSync(dataRoot, { recursive: true, force: true });
  try {
    execFileSync(
      "python",
      ["-m", "retentionops.cli", "events", "--root", dataRoot, "--customers", "150"],
      { cwd: root, stdio: "pipe" },
    );
    return cleanup;
  } catch (error) {
    cleanup();
    throw error;
  }
}
