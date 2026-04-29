Drop the htmx 1.x or 2.x release here as `htmx.min.js`.

Source: https://github.com/bigskysoftware/htmx/releases (download `htmx.min.js`)

Why vendored, not CDN: this app is loopback-only and may run on offline
machines. Pulling htmx from a CDN at runtime would be a hidden internet
dependency we don't want.

Verify the file integrity against the SHA256 listed on the release page
before committing it next to this README.
