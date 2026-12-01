# Home Base agent

A small agent you can grow. It reads `prompt.md` and every skill in
`skills/`, calls Claude, and runs the tools in `tools.py`. Its first skill
is keeping the grocery list.

## Files

- `prompt.md`: who the agent is and how it behaves
- `skills/*.md`: one file per job; all of them are added to the prompt
- `tools.py`: the functions it can call, plus their schemas (`TOOLS`)
- `agent.py`: the loop (model call, run tools, repeat)
- `main.py`: chat in the terminal
- `data/`: where the grocery list is saved (not committed)

## Run it

    cd agent
    python3 -m venv .venv && . .venv/bin/activate
    pip install -r requirements.txt
    export ANTHROPIC_API_KEY=sk-ant-...
    python3 main.py

Then try "add milk, eggs and two loaves of bread" or "what's on the list?".

Tests run offline with a fake model, no key needed:

    python3 -m unittest test_agent

## Settings

- `HOME_BASE_MODEL`: model to use (default `claude-opus-5-5`)
- `HOME_BASE_EFFORT`: `low` (default) up to `max`; higher thinks harder and costs more
- `HOME_BASE_DATA`: folder for saved lists (default `agent/data`)

## Adding things

- New skill: drop a Markdown file in `skills/`. No code change.
- New tool: write a function in `tools.py` and add it to `TOOLS`.
- Different model or provider: change `call_model` in `agent.py`.
