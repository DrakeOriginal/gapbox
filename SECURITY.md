# Security policy

## Supported versions

Only the [latest release](https://github.com/drakeoriginal/gapbox/releases/latest) gets security fixes. Update
before you report a problem.

## Reporting a vulnerability

Report it privately through
[private vulnerability reporting](https://github.com/drakeoriginal/gapbox/security/advisories/new). Do not open a
public issue, discussion or pull request for it. Ordinary bugs go through the same private form.

Please include:

- the Gapbox version and your Windows version and build
- what an attacker could do, for example reach the network, read or change files on the PC, or run code outside the
  sandbox
- the steps to reproduce it, as small as you can make them

You get an answer as soon as possible. The fix ships as soon as it is ready. The advisory names you unless you ask
it not to.

## Scope

In scope:

- software inside the sandbox that reaches the network, the PC's files or the PC itself
- anything that weakens the checks on downloaded files
- a user without administrator rights who can control the runner

Out of scope:

- flaws in Hyper-V, Windows or graphics drivers themselves; report those to their vendors
- attacks that already need administrator rights on the PC

[docs/Security.md](docs/Security.md) describes what the sandbox protects against and its known limits.
