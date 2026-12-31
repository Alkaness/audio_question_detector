# Windows, sessions, tray and hotkeys

The settings window starts a session in Test Mode (a normal window) or Overlay Mode (a frameless, click-through window controlled by global hotkeys). The tray menu and the history window are reachable from the settings window.
Code: `ConfigWindow`, `TestModeWindow`, `OverlayWindow`, `HotkeyManager`, `HotkeyDialog` and `HistoryWindow` in `audio_detector_gui.py`.

## Requirements

### UI-001 Double-press hotkeys
WHEN the key of an overlay action is pressed twice within 0.4 s, THE overlay SHALL run that action. The default keys are F1 hide, F2 show, F3 quit, F4 copy the last answer, F5 toggle click-through, F6 capture the screen, F7 and F8 opacity up and down, F9 and F10 font size up and down, and F11 and F12 scroll up and down. UI-013 lets the user change them. A single press, or two presses further apart, SHALL do nothing.
Verify: test

### UI-002 Clear history
WHEN the user clicks "Clear All History", THE history window SHALL ask for confirmation in a dialog; WHEN the user confirms, it SHALL empty the history file and show 0 entries, and WHEN the user cancels, it SHALL keep the history.
Verify: test

### UI-003 Speech and answer language settings
THE settings window SHALL offer a Speech Language list with Auto-detect followed by every registry language, and an Answer Language field that lists the registry languages and also accepts a typed name. WHEN a session starts, THE settings window SHALL save both choices (`speech_language` and `language`) and pass them to the session, and SHALL show them again the next time it opens.
Verify: test

### UI-004 One session at a time
WHEN a session starts while another session runs, THE settings window SHALL end the running session first. THE tray menu SHALL offer Stop Session, which ends the running session. WHEN a session ends, its window SHALL stop audio capture and hotkey listening, and THE settings window SHALL show again.
Verify: test

### UI-005 Without a tray icon
WHERE no system tray is available, THE "Minimize to tray on close" option SHALL be unchecked and disabled. WHERE the tray icon is not shown (no system tray, or the option is off), closing the settings window SHALL quit the app, and starting a session SHALL minimize the settings window instead of hiding it.
Verify: test

### UI-006 Hotkeys unavailable
IF the overlay cannot listen to global hotkeys (no hotkey library is installed, or on Linux no keyboard can be read), THEN THE overlay SHALL show a notice that says the hotkeys are off, how to turn them on under Linux (membership of the `input` group, which lets every program of that user read the keyboard), and how to stop the session.
Verify: test

### UI-007 Unplugged keyboard
IF reading a keyboard fails because it was unplugged, THEN THE hotkey listener SHALL stop reading that keyboard and keep listening to the others.
Known gap: a keyboard plugged in during a session is used from the next session on.
Verify: test

### UI-008 Interview type is remembered
WHEN a session starts, THE settings window SHALL save the chosen interview type, and WHEN the settings window opens, it SHALL show the saved type.
Verify: test

### UI-009 Update check
WHERE update checks are on, WHEN the settings window opens, THE app SHALL offer an update only if the tag of the latest GitHub release is a higher version number than the running app. Tags that are not version numbers SHALL NOT prompt.
Verify: test

### UI-010 Transcript line shows plain text
WHEN the overlay shows the latest transcription, THE overlay SHALL show the text as transcribed: characters such as `'`, `&` and `<` SHALL appear as themselves, and markup SHALL NOT be interpreted.
Verify: test

### UI-011 Overlay area
WHEN the user selects the overlay area, THE app SHALL save it in screen coordinates. IF the selection is smaller than 100×100 px, THEN THE app SHALL ignore it and let the user select again. WHEN the overlay starts, IF the saved area is malformed, smaller than 100×100 px, or its center is on no screen, THEN THE overlay SHALL cover the primary screen.
Verify: test

### UI-012 Small screens
WHEN the settings window opens, it SHALL fit within the available area of the primary screen and, if that area is tall enough, show all settings without scrolling. THE settings SHALL scroll when they do not fit.
Verify: test

### UI-013 Configurable hotkeys
THE settings window SHALL let the user choose the key that triggers each overlay action and SHALL save the choice. It SHALL offer F1 to F12, Insert, Home, End, Page Up, Page Down, Pause and Scroll Lock, and no letters, digits, Space, Enter or Backspace. IF the chosen key already triggers another action, THEN THE settings window SHALL refuse it and name that action. IF the saved keys are incomplete, contain an unknown key or use a key twice, THEN THE app SHALL use the default keys.
Verify: test

### UI-014 Answers rendered from Markdown
WHEN an answer or a screen analysis finishes, THE Test Mode window and the overlay SHALL show it rendered from Markdown: headings, lists, bold, italics, inline code, and code blocks in a monospace font with their line breaks. HTML in the answer SHALL show as text.
Verify: test

### UI-015 Font size applies to all answers
WHEN the user changes the overlay font size, THE overlay SHALL show all answers at the new size, including the earlier ones.
Verify: test

### UI-016 Bounded overlay buffer
THE overlay SHALL keep only the latest 50 answers, counting audio answers and screen analyses alike. It SHALL remove each older answer whole, together with its question and the messages shown before the next question.
Verify: test

### UI-017 Saved source is selected exactly
WHEN the settings window opens, it SHALL select the saved audio source by an identifier that does not change when devices with other names are added or removed: the PulseAudio source name on Linux, the device and host API names on macOS, and on Windows the device and host API names plus, from the second device with the same names on, its position among them. IF the saved source is no longer present, THEN it SHALL select the first source.
Known limits: on Windows, the choice between devices with the same name is right only while all of them stay connected and Windows lists them in the same order. On macOS, the first of several devices with the same name and host API is selected.
Verify: test

### UI-018 Test Mode on small screens
WHEN Test Mode opens, its window SHALL fit within the available area of the primary screen.
Verify: test

### UI-019 Full setting names
THE settings window SHALL show the full name of the selected transcription provider, answer provider, speech language and answer language at its default width.
Verify: test

### UI-020 Hidden overlay keeps answers and errors
WHILE the overlay is hidden with the hide hotkey, THE overlay SHALL keep adding answers, screen analyses and error messages to its answer area. WHEN the user shows it again, it SHALL show everything that arrived while it was hidden, and an answer that is still streaming SHALL continue under its own question.
Verify: test

### UI-021 Click-through keeps a hidden overlay hidden
WHILE the overlay is hidden with the hide hotkey, WHEN the user toggles click-through, THE overlay SHALL switch the mode and SHALL stay hidden.
Verify: test

### UI-022 Messages stay outside a streaming answer
WHILE an answer or a screen analysis streams in the overlay, WHEN the overlay shows an error or a notice, THE overlay SHALL show it outside that answer, and the answer SHALL continue under its own question without the message in its text.
Verify: test

### UI-023 An ended session stays ended
WHEN a session ends, THE app SHALL close its open region selector. From then on, THE app SHALL NOT show the ended session's window or a selector for it, SHALL NOT start recording for it and SHALL NOT send a screenshot taken for it to a provider, and closing its window again SHALL NOT change a newer session or the default audio source. This also holds for a capture, a portal screenshot request, a hotkey action or a recording start that was pending when the session ended.
Known limits: a screen analysis that was already running when the session ended is not stopped. A region selected within 100 ms before the end may still be captured; the picture is not sent.
Verify: test

### UI-024 Copy keeps the last good answer
WHEN the user runs the copy action, THE overlay SHALL copy the most recently finished audio answer or screen analysis that did not fail. A failed one SHALL NOT replace it. IF none has finished without a failure, THEN THE overlay SHALL leave the clipboard unchanged and SHALL show that there is no answer to copy yet.
Verify: test

### UI-025 Refresh keeps the chosen source
WHEN the user refreshes the source list, THE settings window SHALL keep the chosen source selected, found by the identifier of UI-017. IF the chosen source is no longer present, or the list had no source before the refresh, THEN it SHALL select the saved source, and the first source if the saved one is not present either.
Known limits: a source that was gone at one refresh and is back at the next is not selected again by itself if another source was selected in between. The limits of UI-017 for devices with the same name apply.
Verify: test
