# Screen analysis

Lets the user select a screen region and asks a vision model about it.
Code: `ScreenSelector`, `PortalScreenshot`, `ScreenAnalysisWorker` and `_start_screen_analysis` in `audio_detector_gui.py`, the capture actions of Test Mode and the overlay, and `screen_capture.py`.

## Requirements

### SCR-001 Cancelled and tiny selections
IF the user cancels the region selection with Escape or a right click, or selects a region of 5 × 5 pixels or less, THEN THE selector SHALL report no image and THE window SHALL NOT start an analysis.
Verify: test

### SCR-002 Analysis prompt
WHEN a screenshot is analyzed, THE app SHALL use the coding-solution prompt in Coding mode and the general screen prompt otherwise, and both SHALL tell the model to respond in the selected language and include the conversation topic.
Verify: test

### SCR-003 Capture shows the region selector
WHEN the user starts a screen capture in Test Mode or in the overlay, THE window SHALL get out of the way and show the region selector. WHEN the user selects a region, THE window SHALL stream the analysis of that region into its answer area. SCR-007 says when the window shows again.
Verify: test

### SCR-004 One analysis at a time
IF a capture completes while an earlier analysis of the same window is still running, THEN THE window SHALL keep the running analysis, SHALL NOT start a second one, and SHALL tell the user to wait.
Verify: test

### SCR-005 Failed analyses still finish
WHEN a screen analysis cannot run or fails (the provider has no vision support, the image cannot be encoded, the provider raises, or the model returns no text), THE app SHALL stream the error text as the analysis answer and SHALL finish the analysis with an empty text, so that the window leaves its processing state.
Verify: test

### SCR-006 Parallel answers stay apart
WHILE an answer streams in a window, IF a screen analysis starts streaming in the same window, or the other way round, THEN THE window SHALL show each stream complete under its own heading and SHALL NOT interleave their tokens.
Verify: test

### SCR-007 Window comes back after a capture
WHEN a screen capture ends, because the user selected a region, cancelled, or started another capture during the selection, THE window that started it SHALL show again. IF the user hid the overlay with the hide hotkey before or during the capture, THEN THE overlay SHALL stay hidden. IF the window's session has ended, THEN THE window SHALL stay closed (UI-023).
Verify: test

### SCR-008 Black screenshots are not analyzed
IF a captured region is completely black, THEN THE window SHALL warn that the screen could not be captured and SHALL NOT start an analysis.
Known gap: a region that really is pure black (#000000) everywhere is refused too.
Verify: test

### SCR-009 Capture through the desktop portal
WHERE the app runs in a Linux Wayland session and the desktop offers `org.freedesktop.portal.Screenshot`, THE app SHALL take screenshots through the portal instead of `mss`. IF the portal refuses the request, THEN THE window SHALL say why and SHALL NOT start an analysis. A cancel in the portal SHALL count as a cancelled selection (SCR-001). IF the portal is missing, THEN THE app SHALL capture with `mss` as before.
Verify: test

### SCR-010 One portal request at a time
WHILE a portal screenshot request is pending, THE window SHALL ignore further capture requests.
Verify: test

### SCR-011 Portal images are deleted
WHEN the app has read the image of a portal screenshot (SCR-009), THE app SHALL delete the file named in the portal's answer. IF that file was last changed before the request started, THEN THE app SHALL NOT delete it. IF the file cannot be deleted, THEN THE window SHALL warn and name the file.
Verify: test
