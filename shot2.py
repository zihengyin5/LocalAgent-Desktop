"""Capture the documentation example in the isolated screenshot profile."""


if __name__ == "__main__":
    from shot import capture

    capture("docs-screenshot.png", [
        {"role": "user", "content": "What is 12 x 7? And can you read my notes file?"},
        {"role": "assistant", "content": "12 x 7 = **84**.\n\nPick a local text file and review the excerpt in your draft before sending it."},
    ])
