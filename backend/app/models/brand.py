from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base
from .user import utcnow


class BrandProfile(Base):
    """Business profile for a Product Seller / Brand account."""
    __tablename__ = "brand_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    brand_name: Mapped[str] = mapped_column(String(120), default="")
    business_type: Mapped[str] = mapped_column(String(60), default="ecommerce")
    description: Mapped[str] = mapped_column(String(600), default="")
    target_audience: Mapped[str] = mapped_column(String(200), default="")
    goals: Mapped[str] = mapped_column(String(300), default="")
    budget: Mapped[str] = mapped_column(String(60), default="")
    website: Mapped[str] = mapped_column(String(250), default="")
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BrandProduct(Base):
    """Products listed by a Brand / Product Seller for creator promotions."""
    __tablename__ = "brand_products"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(60), default="")
    price: Mapped[str] = mapped_column(String(40), default="")
    description: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Campaign(Base):
    """Creator marketing campaign created by a Brand / Product Seller."""
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(150))
    business_type: Mapped[str] = mapped_column(String(60), default="ecommerce")
    objective: Mapped[str] = mapped_column(String(200), default="Product Launch & Sales")
    budget: Mapped[str] = mapped_column(String(60), default="")
    min_followers: Mapped[int] = mapped_column(Integer, default=100000)
    min_avg_views: Mapped[int] = mapped_column(Integer, default=50000)
    requires_video_editor: Mapped[bool] = mapped_column(Boolean, default=True)
    preferred_platform: Mapped[str] = mapped_column(String(30), default="instagram")
    deliverables: Mapped[str] = mapped_column(String(400), default="")
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Collaboration(Base):
    """Invitation or active partnership between a Brand / Seller and a Creator."""
    __tablename__ = "collaborations"

    id: Mapped[int] = mapped_column(primary_key=True)
    seller_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    creator_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    creator_key: Mapped[str] = mapped_column(String(80), index=True)
    creator_name: Mapped[str] = mapped_column(String(120))
    creator_handle: Mapped[str] = mapped_column(String(120), default="")
    creator_platform: Mapped[str] = mapped_column(String(30), default="instagram")
    creator_followers: Mapped[int] = mapped_column(Integer, default=0)
    creator_avg_views: Mapped[int] = mapped_column(Integer, default=0)
    creator_followers_shared: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    creator_avg_views_shared: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    creator_metrics_status: Mapped[str] = mapped_column(String(20), default="Not available")
    creator_metrics_source: Mapped[str] = mapped_column(String(80), default="")
    creator_metrics_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    offer_amount: Mapped[str] = mapped_column(String(60), default="")
    message: Mapped[str] = mapped_column(String(600), default="")
    status: Mapped[str] = mapped_column(String(20), default="invited")  # invited, accepted, declined, completed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CreatorDealProfile(Base):
    """Creator opt-in profile for brand deals with verified vs unverified metrics."""
    __tablename__ = "creator_deal_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    open_to_deals: Mapped[bool] = mapped_column(Boolean, default=False)
    niche: Mapped[str] = mapped_column(String(60), default="")
    language: Mapped[str] = mapped_column(String(60), default="")
    location: Mapped[str] = mapped_column(String(80), default="")
    bio: Mapped[str] = mapped_column(String(500), default="")
    share_verified_metrics: Mapped[bool] = mapped_column(Boolean, default=True)
    verified_platform: Mapped[str] = mapped_column(String(20), default="")
    verified_followers: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    verified_avg_views: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    verified_source: Mapped[str] = mapped_column(String(80), default="")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    self_reported_followers: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    self_reported_avg_views: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
