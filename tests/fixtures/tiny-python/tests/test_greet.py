from tiny_python import greet


def test_greet_returns_a_greeting():
    assert greet("flok") == "Hello, flok!"
