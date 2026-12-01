"""Chat with Home Base in the terminal.

    python3 main.py

Type a message and press Enter. Ctrl-D or "quit" to leave.
"""

import anthropic

from agent import Agent


def main():
    agent = Agent(anthropic.Anthropic())  # reads ANTHROPIC_API_KEY
    print("Home Base. What do you need? (quit to exit)")
    while True:
        try:
            text = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if text.lower() in {"quit", "exit"}:
            break
        if not text:
            continue
        try:
            print(agent.ask(text))
        except Exception as err:  # e.g. no API key, network down
            print(f"(couldn't reach the model: {err})")


if __name__ == "__main__":
    main()
