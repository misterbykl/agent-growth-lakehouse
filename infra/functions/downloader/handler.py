"""Download one hourly GH Archive file into the raw layer (ADR-0004).

Placeholder until issue #6: any message fails and, after the retries, ends up
in the dead-letter queue, so nothing is lost if the stack is deployed early.
"""


def handler(event, context):
    raise NotImplementedError("The downloader is implemented in issue #6.")
