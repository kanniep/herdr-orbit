// The compiled launcher prepends cached.py to a repeated tool's argv. Test fakes match
// the tool path positionally, so drop the launcher argument before the fake sees it.
// Mirrors upstream director-host.js's withoutLauncher; applied at each main.js load site.
export const withoutLauncher = exec => (cmd, args, opts) =>
  exec(cmd, args[0]?.endsWith("/cached.py") ? args.slice(1) : args, opts);
export const stripLauncher = source =>
  source.replaceAll("exec(interpreter(name)", `(${withoutLauncher})(exec)(interpreter(name)`);
