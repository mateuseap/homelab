// Puts each package with the fix in the place of the old one, inside an image. What the new one needs comes along
// only when the version that is already there does not fit. safe.py runs it while the image is built.
const fs = require("fs"), path = require("path"), semver = require("/semver");
const read = dir => JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));

function found(dir, name) {
  for (let at = dir; ; at = path.dirname(at)) {
    const here = path.join(at, "node_modules", name);
    if (path.basename(at) !== "node_modules" && fs.existsSync(path.join(here, "package.json"))) return read(here).version;
    if (at === "/") return null;
  }
}

function complete(dir, from) {
  for (const [name, range] of Object.entries(read(dir).dependencies ?? {})) {
    const has = found(dir, name);
    if (has && semver.satisfies(has, range)) continue;
    const own = path.join(dir, "node_modules", name);
    fs.cpSync(path.join(from, name), own, { recursive: true });
    complete(own, from);
  }
}

for (const [n, [place, name]] of JSON.parse(process.argv[2]).entries()) {
  const dir = fs.realpathSync(place), from = `/fix/${n}/node_modules`;
  for (const old of fs.readdirSync(dir)) if (old !== "node_modules") fs.rmSync(path.join(dir, old), { recursive: true });
  fs.cpSync(path.join(from, name), dir, { recursive: true });
  complete(dir, from);
}
