/**
 * browser-sandbox.js: how capture-deep and x-cookie-import start Chromium.
 *
 * Security Rule 12: a browser that opens captured pages runs with Chromium's sandbox.
 * Playwright turns it OFF unless a launch says `chromiumSandbox: true` (it adds
 * --no-sandbox otherwise), so every launch spreads SANDBOX. Where the sandbox can't
 * start, the capture stops and says what to do; it never goes on without it.
 */
"use strict";

const SANDBOX = Object.freeze({ chromiumSandbox: true });

const UBUNTU_DOC = "https://documentation.ubuntu.com/security/security-features/privilege-restriction/apparmor/#apparmor-unprivileged-user-namespace-restrictions";

/**
 * What to tell the user when a launch failed because the sandbox can't start, else null.
 * Playwright swaps Chromium's own error for a box that says to launch without the sandbox
 * ("Chromium sandboxing failed! ... 'chromiumSandbox: false'"): that text never reaches the user.
 */
function sandboxHelp(err, platform = process.platform, uid = process.getuid ? process.getuid() : null) {
  const text = String((err && err.message) || err || "");
  if (!/Chromium sandboxing failed|No usable sandbox|crbug\.com\/(357670|638180)|sandbox_host_linux|setuid sandbox|zygote_host_impl_linux|without --no-sandbox/i.test(text)) return null;
  const head = "Chromium's sandbox can't start on this computer, so the page was not opened. " +
    "Athena never opens a page here without it.";
  const clipper = "The Obsidian Web Clipper saves the page from your own browser and needs no change.";
  if (uid === 0) return `${head}\nChromium's sandbox doesn't run as root (the usual case in a container): run kb as a normal user.\n${clipper}`;
  if (platform !== "linux") return `${head}\n${clipper}`;
  return `${head}\nUbuntu 23.10 and later, and some other Linux systems, only let programs with an AppArmor profile use what the sandbox needs. ` +
    `Add a profile for this one browser; leave the restriction on for the rest of the system. Ubuntu's documentation: ${UBUNTU_DOC}\n${clipper}`;
}

module.exports = { SANDBOX, sandboxHelp };
