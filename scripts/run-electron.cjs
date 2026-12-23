const { spawn } = require("node:child_process");

delete process.env.ELECTRON_RUN_AS_NODE;
const electronExecutable = require("electron");
const child = spawn(electronExecutable, ["."], {
  env: process.env,
  stdio: "inherit",
  windowsHide: false,
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => child.kill());
}
child.on("error", error => {
  console.error(`Could not launch Electron: ${error.message}`);
  process.exitCode = 1;
});
child.on("exit", (code, signal) => {
  process.exitCode = code ?? (signal === "SIGINT" ? 130 : 1);
});
