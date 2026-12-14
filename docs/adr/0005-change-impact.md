# ADR 0005: Change-impact review

The change-impact review reads the temporal neighbourhood of the repository, the pull request, and the files in the diff. It renders a comment from those neighbours. The pull request title and body are not inputs to that comment, so text in the diff cannot change what would be posted.

The comment is stored as an action in `pending_approval`. LangGraph pauses on `interrupt` until a person resumes the same checkpoint thread. Resume posts the stored comment, or marks the action rejected. A resume payload cannot replace the comment. The draft job does not receive a GitHub token. The resume job reads the token only when the decision is approval, and it does so before opening the database.

There is no HTTP route. The webhook handler does not enqueue this review, so an inbound pull-request event cannot post a comment by itself.
