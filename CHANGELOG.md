# Changelog

Notes for users of each release: what to do before updating, what is new, what behaves differently, what was fixed. The release workflow publishes the section
of the released version on its release page and refuses a version without one.

## 1.1.1 (2026-12-29)

### Fixed

- `list` or `download` may stand anywhere on the command line. Directly after `--log` or `--exclude-platform` it was taken for their value, and the run stopped
  with "the following arguments are required: command".

## 1.1.0 (2026-12-29)

### Before you update

- Let any download by version 1.0.x finish first: 1.1.0 cannot tell that it is still running. If a killed 1.0.x run left `.humble-lock` in the library folder, delete that file.
- A bundle or product folder that is a link to a place outside the library is no longer downloaded into; its files are reported as failed. The library folder itself may still be a link.

### New

- Path and name lengths follow the system instead of 260 characters everywhere (#2). On Windows the limit is still 260 unless long paths are switched on.
- Progress is shown while the library is read.
- `download --use-cache` works from the last `list` or `download` instead of reading the whole library again.
- Files that are empty on Humble's own server are remembered and only reported; `--retry-broken` tries them again.
- `--log` also writes the output to a file, and every option has a short form.
- A crashed or killed run no longer blocks the next one.
- Safer handling of site data, download links and library folders that others can write to.

### Known problem

- Put `list` or `download` first on the command line. Directly after `--log` or `--exclude-platform` it is taken for their value, and the run stops with "the following arguments are required: command".

## 1.0.2 (2026-12-27)

### New

- Runs with Python 3.11 and newer; before, 3.15 was required (#1). Only 3.15 has been tried against Humble itself. The ready-made executables need no Python.

## 1.0.1 (2026-11-21)

### Fixed

- Humble's firewall (Cloudflare) had started to refuse the request that lists the Purchased tab, so no run got through. The tool now names itself in its requests
  and sends the header a browser would send, and is let through again.

### Different

- A refusal by the firewall is reported as "Cloudflare blocked the request" instead of "Session lost": new cookies do not help against it.

## 1.0.0 (2026-11-16)

First public release, for the Humble site as redesigned in late 2026.

- Downloads the DRM-free files of your bundles and purchases and checks each one.
- Takes over a library made by `hbd`: files that are already there are not downloaded again.
- Never overwrites or deletes your files: an old version is kept under a new name.
