# v0.11.8

- Remove unnecessary Personal display preferences / Connected greenhouse status panels from Settings.
- Settings now has a dedicated small script to show the greenhouse name and source; threshold editing remains intact.
- Add owner-checked DELETE endpoint for individual planting batches.
- Add delete confirmation and crop-list refresh to the simple Growth page.
- Delete batch-dependent check-ins and notes using existing FK cascade; unrelated greenhouse/sensor data stays untouched.
- Add isolated regression test. No migration required.
