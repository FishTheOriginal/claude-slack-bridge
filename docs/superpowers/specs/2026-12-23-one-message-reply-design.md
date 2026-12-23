# Reply text, files and summary in one message

**Intent.** A reply with `@@attach` files arrives as two messages: the file
message, then the summary (changed files + grey meta line). The user wants one.

**Cause.** `files.completeUploadExternal` stores `section` and `context` blocks
but Slack does not draw them.

**Approaches.**
1. Summary as normal-size rich text on the file share: one message, loses grey.
2. Images as `image` blocks in a normal message: keeps grey, images only.
3. **Chosen:** post a normal message (text + summary), then attach the files to
   it with `chat.update(file_ids=...)`. One message, any file type, nothing
   lost. Confirmed in the user's client with a text file and an image.

**Behaviour.**
- Text and/or summary present: message first, files attached to it (up to 10;
  more follow as file messages).
- Files only, no summary: one file share, as now.
- Attach refused: the files are uploaded again and shared as a file message
  under the reply. Nothing is lost.
- No file makes it: the text and summary are posted anyway.

**Non-goals.** The live status message and replies without files do not change.
