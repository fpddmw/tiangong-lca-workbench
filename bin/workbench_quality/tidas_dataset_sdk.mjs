/** Process/Source bridge using the CLI-bundled SDK, without installing packages. */
import { readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";

try {
  const [cliEntry, kind] = process.argv.slice(2);
  if (!["process", "source"].includes(kind)) throw new Error("Expected process or source");
  const req = createRequire(realpathSync(cliEntry));
  const sdk = req("@tiangong-lca/tidas-sdk");
  const factory = kind === "process" ? sdk.createProcess : sdk.createSource;
  if (typeof factory !== "function") throw new Error("Configured SDK lacks the requested factory");
  const entity = factory(JSON.parse(readFileSync(0, "utf8")));
  const verdict = entity.validate();
  if (!verdict.success) throw new Error(JSON.stringify(verdict.error?.issues ?? verdict.validationIssues ?? verdict));
  process.stdout.write(JSON.stringify(entity.toJSON()) + "\n");
} catch (error) {
  process.stderr.write(String(error.message) + "\n");
  process.exitCode = 1;
}
