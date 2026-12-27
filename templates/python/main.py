"""Sample command for the Python starter."""

import argparse


def count_words(text):
    return len(text.split())


def main():
    parser = argparse.ArgumentParser(description="Python starter word counter")
    parser.add_argument("text", help="Text to count, in quotes")
    args = parser.parse_args()
    print(f"Starter example | Words counted = {count_words(args.text)}")


if __name__ == "__main__":
    main()
