const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const venvPython = process.platform === "win32"
  ? path.join(root, ".venv", "Scripts", "python.exe")
  : path.join(root, ".venv", "bin", "python");

function run(command, args) {
  const result = spawnSync(command, args, { cwd: root, stdio: "inherit", windowsHide: true });
  if (result.error || result.status !== 0) return false;
  return true;
}

if (!fs.existsSync(venvPython)) {
  const candidates = process.env.PYTHON
    ? [[process.env.PYTHON, []]]
    : process.platform === "win32"
      ? [["py", ["-3"]], ["python", []]]
      : [["python3", []], ["python", []]];
  let created = false;
  for (const [command, prefix] of candidates) {
    if (run(command, [...prefix, "-m", "venv", ".venv"]) && fs.existsSync(venvPython)) { created = true; break; }
  }
  if (!created) {
    console.error("Could not create .venv. Install Python 3.11+ and retry npm run backend:install.");
    process.exit(1);
  }
}

if (!run(venvPython, ["-m", "pip", "install", "-r", path.join("backend", "requirements.txt")])) {
  console.error("Backend dependency installation failed. Check Python, pip, and network access.");
  process.exit(1);
}
