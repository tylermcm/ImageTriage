from image_triage.qml_shell.editor_keys import SpacePress


def test_space_is_scoped_to_the_editor_and_ignores_modified_shortcuts():
    calls = []
    press = SpacePress(lambda: calls.append(True))
    assert not press.consume(0x20, True, False, False)
    assert not press.consume(0x20, True, True, True)
    assert not press.consume(0x41, True, True, False)
    assert not calls


def test_space_press_is_consumed_once_including_repeats_after_return_to_grid():
    calls = []
    press = SpacePress(lambda: calls.append(True))
    assert press.consume(0x20, True, True, False)
    assert press.consume(0x20, True, False, False)
    assert press.consume(0x20, False, False, False)
    assert len(calls) == 1
    assert not press.consume(0x20, True, False, False)
    assert press.consume(0x20, True, True, False)
    assert len(calls) == 2


def test_the_system_wide_key_hook_is_on_only_while_the_editor_is_up():
    """Windows runs a low-level keyboard hook on our main thread for every key pressed in any app: left on, a busy moment in the app
    (a clip being read) made typing lag everywhere. It is on from the editor starting until it has closed, and not otherwise."""
    from image_triage.qml_shell import editor_host
    from image_triage.qml_shell.editor_host import CLOSING, EDITING, IDLE, STARTING, EditorHost

    class Hook:
        def __init__(self):
            self.on, self.held = False, False

        def start(self):
            self.on = True

        def stop(self):
            self.on = False

        def holding(self):
            return self.on and self.held

    host = EditorHost.__new__(EditorHost)
    hook = Hook()
    host._space_shortcut, host._state = hook, IDLE
    host._sync_space_hook()
    assert not hook.on, "no editor: no hook"
    for state in (STARTING, EDITING, CLOSING):
        host._state = state
        host._sync_space_hook()
        assert hook.on, state
    hook.held = True                       # a Space held as it closes: its release is still swallowed
    host._state = IDLE
    later = []
    import unittest.mock as mock
    with mock.patch.object(editor_host.QTimer, "singleShot", lambda ms, fn: later.append(fn)):
        host._sync_space_hook()
    assert hook.on and later, "kept on until the key is let go"
    hook.held = False
    later[0]()
    assert not hook.on
