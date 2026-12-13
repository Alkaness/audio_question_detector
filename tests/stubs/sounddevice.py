"""Replaces the real module in tests. Importing that one fails on Linux when no audio server is running."""
InputStream = query_devices = None  # tests patch what they use
