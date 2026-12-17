# Event history

The [reader](events.py) accepts a guarded project window and selected run identities. The caller verifies the window after projection and before delivery. No background reader, model call, workflow hook or provider log participates.

## Event scope

The Director view includes the selected timeline with dispatch, questions and supervision. Assignment facts require the project binding. The worker view selects an exact verified attempt and confirmed children. The task view follows the same task ID across selected runs and agent generations. Agent labels never establish identity. A worker provider requires separate host evidence.

Each row retains the owning run, source, sequence and available UTC recording time. A Core event can carry several facts. Applied IDs select the event files. The reader verifies the queue, run, event ID, sequence and file identity. Duplicate or missing evidence limits coverage. Order across independent streams remains partial. Check intervals use the matching preparation and receipt. Confirmed agent intervals use pickup and verification.

## Read limits

One Core page selects up to 32 applied records across up to 16 runs. Each selected directory admits up to 4,096 entries. The applied list in the selected queue index supplies page order. Only matching files enter the decoder. A page admits 16 MiB of stored bytes and 16 MiB of decoded data. Compressed payloads and shared chunks require length and digest verification. A page exposes at most 256 Core facts. A Director page reads up to 32 timeline positions from the already selected state. A changed Director file requires a new decode of the selected JSON.

The reader marks incomplete coverage for unsafe or missing records. The projection omits raw task bodies, questions, answers, commands, paths and log text. The [local tests](../tests/test-monitor-events.py) exercise the scopes, storage formats, negative cases and read bounds.
