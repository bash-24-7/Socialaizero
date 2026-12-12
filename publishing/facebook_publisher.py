"""Retired Facebook Graph publisher compatibility stub.

SocialAI Zero publishes through the Meta Business Suite Android workflow.
This module remains only so older imports fail closed with an explicit,
auditable error instead of silently selecting a second publishing path.
"""

from publishing.meta_client import LegacyGraphPublishingDisabled, MetaClient


class FacebookPublisher:
    def __init__(self, client=None):
        self.client = client or MetaClient()

    def publish_text(self, page_id, text, access_token):
        del page_id, text, access_token
        raise LegacyGraphPublishingDisabled(
            "Direct Facebook Graph publishing is disabled; use the "
            "Meta Business Suite Android publisher."
        )

    def publish_image_url(self, page_id, image_url, caption, access_token):
        del page_id, image_url, caption, access_token
        raise LegacyGraphPublishingDisabled(
            "Direct Facebook Graph publishing is disabled; use the "
            "Meta Business Suite Android publisher."
        )
