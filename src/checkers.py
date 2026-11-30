def _read_sensitive_input(prompt, *, show_input=True):
    """Read target input with normal terminal echo."""
    try:
        return input(prompt).strip()
    except (EOFError, OSError):
        print("Cannot read input. Please use an interactive terminal.")
        return None


def _run_email_check_menu(check, *, show_input=False):
    email = _read_sensitive_input("Enter the email to check: ", show_input=show_input)
    if email is not None:
        check(email)


def _run_username_check_menu(check, *, show_input=False):
    username = _read_sensitive_input("Enter the username to check: ", show_input=show_input)
    if username is not None:
        check(username)
