"""Tests never touch the user's list of conversations (goa.recent): every run, and every child it starts, writes
to a list of its own."""
import os
import tempfile

os.environ["GOA_CONVERSATIONS"] = os.path.join(tempfile.mkdtemp(prefix="goa-tests-recent-"), "conversations.json")
