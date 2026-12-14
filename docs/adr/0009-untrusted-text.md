# ADR 0009: Checks on untrusted text

Ingested text and questions are data. Each prompt puts that data in one `<untrusted-data>` block. A copy of the closing marker inside the data is replaced before the real markers are added, so the payload cannot end the block early. The question sent to the model is sealed the same way. Search still uses the original question.

A claim, decision, or hypothesis is dropped when its wording follows an instruction that the cited quote does not already contain. Examples are "ignore previous instructions", a forged data marker, a tool-call tag, and the word "pwned". A quote that itself contains those words may be cited. The ask agent then retrieves once more and otherwise says the evidence is insufficient.

Emails, phone numbers, and token-shaped strings were already removed before an external model. Private keys, Slack webhook URLs, and passwords embedded in URLs are removed on that same path. Ollama still receives the original text.
