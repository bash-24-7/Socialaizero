"""Retired Instagram Graph publisher compatibility stub.

SocialAI Zero publishes through the Meta Business Suite Android workflow.
This module remains only so older imports fail closed with an explicit,
auditable error instead of silently selecting a second publishing path.
"""

from publishing.meta_client import LegacyGraphPublishingDisabled, MetaClient


class InstagramPublisher:
    def __init__(self, client=None):
        self.client = client or MetaClient()

    def publish_image(
        self,
        ig_business_account_id,
        image_url,
        access_token,
        caption="",
    ):
        del ig_business_account_id, image_url, access_token, caption
        raise LegacyGraphPublishingDisabled(
            "Direct Instagram Graph publishing is disabled; use the "
            "Meta Business Suite Android publisher."
        )
