/**
 * Regenerates config/providers/higgsfield_catalog.json from an upstream
 * OpenHiggsfield checkout by executing the upstream catalog and request mapper
 * (src/generation/catalog/index.ts and src/generation/to-platform.ts).
 *
 * Usage (developer machine, not CI):
 *   npx --yes tsx@4.19.2 scripts/providers/extract_higgsfield_catalog.ts \
 *       /path/to/open-higgsfield <upstream-commit-sha>
 *
 * The output records only identifiers, capability caps, setting names and the
 * platform paths/body keys that the upstream mapper produces. No upstream
 * prose, styling or code is copied. The upstream repository carries no
 * LICENSE file at the audited commit, so its source must not be vendored.
 */
import { writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [, , upstreamArg, commitArg, outArg] = process.argv;
if (!upstreamArg || !commitArg) {
  console.error("usage: extract_higgsfield_catalog.ts <upstream-dir> <commit-sha> [out-file]");
  process.exit(2);
}
const upstream = resolve(upstreamArg);
const outFile = resolve(outArg ?? join(__dirname, "..", "..", "config", "providers", "higgsfield_catalog.json"));

async function main() {
  const catalog: any = await import(pathToFileURL(join(upstream, "src/generation/catalog/index.ts")).href);
  const mapper: any = await import(pathToFileURL(join(upstream, "src/generation/to-platform.ts")).href);
  const models: any[] = catalog.MODELS;

  const defaults = (settings: Record<string, any>) => {
    const out: Record<string, unknown> = {};
    for (const [key, field] of Object.entries(settings)) out[key] = field.default;
    return out;
  };
  const probe = (model: any, withStart: boolean) => {
    const plane = {
      model: model.id,
      prompt: { text: "probe" },
      media: withStart ? { start: [{ id: "probe-start", url: "https://example.invalid/start.png", role: "start" }] } : {},
      settings: defaults(model.settings),
    };
    try {
      const mapped = mapper.toPlatform(plane);
      return { path: mapped.path, body_keys: Object.keys(mapped.body).sort() };
    } catch (error: any) {
      return { error: String(error?.message ?? error).slice(0, 120) };
    }
  };

  const entries = models.map((model) => ({
    id: model.id,
    surface: model.surface,
    label: model.label,
    role_caps: model.roles,
    settings: Object.fromEntries(
      Object.entries(model.settings).map(([key, field]: [string, any]) => [
        key,
        field.type === "enum"
          ? { type: "enum", values: field.values, default: field.default }
          : field.type === "range"
            ? { type: "range", min: field.min, max: field.max, default: field.default, step: field.step ?? null }
            : { type: "boolean", default: field.default },
      ]),
    ),
    probe_text: probe(model, false),
    probe_start_frame: model.roles?.start ? probe(model, true) : null,
  }));

  const out = {
    schema_version: 1,
    upstream: {
      repository: "https://github.com/wide-trace/open-higgsfield",
      commit: commitArg,
      license: "NONE_FOUND_AT_COMMIT (no LICENSE file; do not vendor)",
    },
    generator: "scripts/providers/extract_higgsfield_catalog.ts (tsx@4.19.2)",
    model_count: entries.length,
    models: entries,
  };
  writeFileSync(outFile, JSON.stringify(out, null, 2) + "\n", "utf-8");
  console.log(`wrote ${entries.length} models to ${outFile}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
