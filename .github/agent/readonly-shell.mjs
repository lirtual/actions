import { chmodSync, chownSync, mkdirSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const TOOL_NAMES = ["cat", "git"];
const TOOL_SCRIPT = `#!/bin/sh
set -eu
tool=\${0##*/}
deny() { echo "read_only_shell_command_denied" >&2; exit 126; }
workspace=$(/usr/bin/realpath -e -- "\${PI_AGENT_WORKSPACE:?}") || deny
check_path() {
  [ "$#" -eq 1 ] || deny
  resolved=$(/usr/bin/realpath -e -- "$1") || deny
  case "$resolved" in "$workspace"|"$workspace"/*) ;; *) deny ;; esac
}
case "$tool" in
  cat)
    [ "$#" -gt 0 ] || deny
    for argument do
      case "$argument" in
        -n|-b|-s|-E|-T|-v|-A) ;;
        -*) deny ;;
        *) check_path "$argument" ;;
      esac
    done
    exec /usr/bin/cat "$@"
    ;;
  git)
    [ "$#" -gt 0 ] || deny
    subcommand=$1
    case "$subcommand" in status|diff|log|show|rev-parse) shift ;; *) deny ;; esac
    for argument do
      case "$argument" in
        --output|--output=*|-o|-o?*|--ext-diff|--textconv|--no-index|--git-dir|--git-dir=*|--work-tree|--work-tree=*|-C|-C?*) deny ;;
      esac
    done
    exec /usr/bin/git --no-pager -c core.pager=cat -c diff.external= "$subcommand" "$@"
    ;;
  *) deny ;;
esac
`;

function validateDirectory(directory) {
  if (typeof directory !== "string" || !path.isAbsolute(directory) ||
      path.resolve(directory) !== directory || !/^[A-Za-z0-9_./-]+$/.test(directory)) {
    throw new Error("readonly_shell_path_invalid");
  }
}

export function installReadOnlyShell(directory) {
  validateDirectory(directory);
  const binDirectory = path.join(directory, "bin");
  mkdirSync(directory, { recursive: false, mode: 0o755 });
  mkdirSync(binDirectory, { recursive: false, mode: 0o755 });
  const toolScript = path.join(directory, "ro-tool");
  writeFileSync(toolScript, TOOL_SCRIPT, { flag: "wx", mode: 0o555 });
  for (const name of TOOL_NAMES) symlinkSync(toolScript, path.join(binDirectory, name));
  if (process.getuid?.() === 0) {
    chownSync(directory, 0, 0);
    chownSync(binDirectory, 0, 0);
    chownSync(toolScript, 0, 0);
  }
  chmodSync(directory, 0o755);
  chmodSync(binDirectory, 0o755);
  chmodSync(toolScript, 0o555);
  return { binDirectory, toolScript };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const [directory] = process.argv.slice(2);
    installReadOnlyShell(directory);
    console.log("Read-only Bash command environment installed.");
  } catch {
    console.error("readonly_shell_install_failed");
    process.exitCode = 1;
  }
}
