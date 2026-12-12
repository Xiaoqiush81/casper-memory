# Data model

| Table | Responsibility |
|---|---|
| `conversations` | Imported or local conversation metadata |
| `messages` | Raw source and locally generated messages |
| `subject_state` | Stable reviewed identity and behavior state |
| `subject_state_revisions` | Previous subject-state values and change reasons |
| `memories` | Candidate, active, archived, or rejected long-term memory |
| `memory_sources` | Evidence links from a memory to source messages |
| `memory_revisions` | Previous memory values and correction reasons |
| `messages_fts` | Search index for source messages |
| `memories_fts` | Search index for long-term memory |
| `schema_migrations` | Applied additive schema migrations |

IDs are application-generated UUID strings. Timestamps are UTC Unix seconds. Provider secrets are deliberately absent from the schema.

