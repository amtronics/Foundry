"""Script-free pages for the private Foundry gateway."""

from html import escape


def _login(enabled):
    if not enabled:
        return """
        <p>Use your GitHub account to open your workspace.</p>
        <a class="button primary" href="/oauth2/github">Sign in with GitHub</a>
        <footer>
          <a href="/account/password">Set up a password</a>
          <p>Verify with GitHub once to enable password sign-in.</p>
        </footer>"""
    return """
        <form action="/login" method="post">
          <label for="password">Password</label>
          <input id="password" name="password" type="password" autocomplete="current-password" required>
          <button class="primary" type="submit">Sign in</button>
        </form>
        <div class="divider">or</div>
        <a class="button" href="/oauth2/github">Sign in with GitHub</a>
        <footer><a href="/account/password">Reset password with GitHub</a></footer>"""


def _settings(enabled, token):
    hidden = f'<input type="hidden" name="token" value="{escape(token)}">'
    remove = f"""
        <details>
          <summary>Remove password</summary>
          <p>Only GitHub sign-in will remain available. Other sessions will be signed out.</p>
          <form action="/account/password/disable" method="post">
            {hidden}
            <button class="danger" type="submit">Confirm removal</button>
          </form>
        </details>""" if enabled else ""
    return f"""
        <p>Sign in with just a password. GitHub stays available for sign-in and recovery.</p>
        <form action="/account/password" method="post">
          {hidden}
          <label for="password">New password</label>
          <input id="password" name="password" type="password" autocomplete="new-password"
                 aria-describedby="requirements" minlength="15" maxlength="128" required>
          <p id="requirements">Use 15–128 characters. Letters and numbers are enough.</p>
          <label for="confirm">Confirm password</label>
          <input id="confirm" name="confirm" type="password" autocomplete="new-password"
                 minlength="15" maxlength="128" required>
          <p>Saving keeps you signed in here and signs out other sessions.</p>
          <button class="primary" type="submit">Save password</button>
        </form>
        {remove}
        <footer class="links"><a href="/">Back to dashboard</a><a href="/oauth2/logout">Sign out</a></footer>"""


def page(view, *, enabled=False, token="", error="", notice=""):
    """Only display gateway messages and a session-bound form token."""
    if view == "login":
        title, content = "Sign in to Foundry", _login(enabled)
    elif view == "settings":
        title = "Change password" if enabled else "Set a password"
        content = _settings(enabled, token)
    elif view == "verify":
        title = "Verify your account"
        content = """
        <p>This form has expired. Your password hasn’t changed. Verify with GitHub to open a new form.</p>
        <a class="button primary" href="/account/password">Open password settings</a>
        <footer><a href="/">Back to Foundry</a></footer>"""
    elif view == "logout":
        title = "Sign out of Foundry?"
        content = """
        <p>You'll need to sign in again to open this workspace.</p>
        <form action="/oauth2/logout" method="post">
          <button class="primary" type="submit">Sign out</button>
        </form>
        <a class="button" href="/">Cancel</a>"""
    else:
        raise ValueError("Unknown account page")
    message = ""
    if error:
        message = f'<p class="error" role="alert">{escape(error)}</p>'
    elif notice:
        message = f'<p class="notice" role="status">{escape(notice)}</p>'
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} · Foundry</title>
  <link rel="icon" href="/login-logo.svg">
  <link rel="stylesheet" href="/login.css">
</head>
<body>
  <main>
    <div class="brand"><img src="/login-logo.svg" alt="" width="33" height="33">Foundry</div>
    <section aria-labelledby="title">
      <h1 id="title">{title}</h1>
      {message}
      {content}
    </section>
  </main>
</body>
</html>""".encode("utf-8")
