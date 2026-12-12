# Casper Memory project

This is a local-first personal memory runtime. Preserve these boundaries:

- SQLite is the source of truth. Remote services are optional adapters, never required for local use.
- Raw imported conversations are immutable evidence. Corrections create memory revisions; they do not rewrite source messages.
- Models may propose candidate memories but may not silently activate, overwrite, or delete long-term memory.
- Keep provider secrets in environment variables. Never return them to the browser or store them in SQLite, logs, fixtures, or Git.
- Bind locally by default. Treat remote access and Cloudflare integration as a separate hardened deployment step.
- Prefer small, inspectable modules and migrations over framework-heavy abstractions.

