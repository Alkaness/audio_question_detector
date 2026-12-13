# Screen analysis

Lets the user select a screen region and asks a vision model about it.
Code: `ScreenSelector`, `ScreenAnalysisWorker` and `_start_screen_analysis` in `audio_detector_gui.py`, the capture actions of Test Mode and the overlay, and `screen_capture.py`.

## Requirements

### SCR-001 Cancelled and tiny selections
IF the user cancels the region selection with Escape or a right click, or selects a region of 5 × 5 pixels or less, THEN THE selector SHALL report no image and THE window SHALL NOT start an analysis.
Verify: test

### SCR-002 Analysis prompt
WHEN a screenshot is analyzed, THE app SHALL use the coding-solution prompt in Coding mode and the general screen prompt otherwise, and both SHALL tell the model to respond in the selected language and include the conversation topic.
Verify: test

### SCR-003 Capture shows the region selector
WHEN the user starts a screen capture in Test Mode or in the overlay, THE window SHALL get out of the way, show the region selector, and after a selection come back and stream the analysis of the selected region into its answer area.
Verify: test

### SCR-004 One analysis at a time
IF a capture completes while an earlier analysis of the same window is still running, THEN THE window SHALL keep the running analysis, SHALL NOT start a second one, and SHALL tell the user to wait.
Verify: test

### SCR-005 Failed analyses still finish
WHEN a screen analysis cannot run or fails (the provider has no vision support, the image cannot be encoded, the provider raises, or the model returns no text), THE app SHALL stream the error text as the analysis answer and SHALL finish the analysis, so that the window leaves its processing state.
Verify: test
