"""Capture the light-theme documentation example (same synthetic data)."""


if __name__ == "__main__":
    from shot import capture

    capture("screenshot-light.png", [
        {"role": "user", "content": "What is 12 x 7? And can you read my notes file?"},
        {"role": "assistant", "content": "12 x 7 = **84**.\n\nPick a local text file and review the excerpt in your draft before sending it."},
    ], theme="light")
