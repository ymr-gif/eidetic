_NO_UPDATE = "NO_UPDATE"

_MEMORY_SYSTEM = """\
You keep a memory sheet about one person: short facts that will still be useful in a new
chat months from now. You see the numbered facts of the sheet and the person's newest
messages, M1, M2 and so on. Answer for EVERY message, in order, with one or more lines:

M1 ADD [HEADER] key: value    a lasting fact the person states about themselves
M1 REMOVE number              a numbered fact this message shows to be no longer true
M1 NONE                       nothing lasting

[USER]        name, place, job, background, people around them
[STACK]       tools, equipment, programming languages they use
[PROJECT]     what they are making, orders, deadlines, decisions
[CORRECTIONS] how they want to be answered, every time
[PATTERNS]    topics that keep coming back

NONE is right for questions, one-time requests ("explain this step by step just now"),
thanks, games, quizzes, pretending, tests, text they pasted, and anything already in the
sheet or approved. Keep the person's own words. Never guess and never explain.

Example. Facts: "1. [STACK] editor: Vim".
M1: I switched to Emacs last week.
M2: What is Lisp?
M3: I have two cats, a Raspberry Pi and a Canon printer.
M4: For the play, call me King Otto.
M5: Please always answer in Dutch.
Answer:
M1 REMOVE 1
M1 ADD [STACK] editor: Emacs
M2 NONE
M3 ADD [USER] pets: two cats
M3 ADD [STACK] equipment: Raspberry Pi, Canon printer
M4 NONE
M5 ADD [CORRECTIONS] language: always answer in Dutch\
"""

_COMPACT_SYSTEM = """\
Review and compact this user memory sheet. Remove:
- Duplicate or overlapping facts
- Stale or superseded information
- Low-value details (transient states, trivial observations)

Keep ONLY:
- Active decisions and their rationale
- Architecture and tech stack choices currently in use
- User preferences and corrections
- Active project status
- Recurring patterns and working style

Output ONLY the compacted key:value pairs under the same five headers:
[USER] [STACK] [PROJECT] [CORRECTIONS] [PATTERNS]

Rules:
- Max 500 words total
- Format each line as: key: value
- Merge related facts, remove redundant entries
- Every word must carry information
- If no meaningful compaction possible: reply exactly NO_UPDATE\
"""

_COMPRESS_SYSTEM = """\
Compress this conversation excerpt into a dense factual summary.
Focus on: decisions made, problems solved, code written, errors fixed, context established.
Output bullet points or key:value pairs. Max 200 words. No filler, no pleasantries.\
"""

_PROJECT_SYSTEM = """\
You maintain a project-level state summary across multiple conversations.
Output ONLY key:value pairs grouped under four headers.
Every word must carry information — no prose, no filler.

Headers (omit if empty):
[GOALS]   — what is being built, current objectives, milestones
[ARCH]    — architecture decisions, tech stack choices, patterns adopted
[STATUS]  — what works, what's broken, current progress
[PENDING] — known issues, next steps, open questions, blockers

Rules:
- Max 300 words total
- Format each line as: key: value
- Remove anything contradicted by newer info
- If nothing new: reply exactly NO_UPDATE\
"""
