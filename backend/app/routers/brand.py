"""Brand / Product Seller endpoints: business profile, products, campaigns, creator matching & collaborations."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..integrations.base import PlatformError
from ..integrations.registry import ADAPTERS
from ..models.brand import BrandProduct, BrandProfile, Campaign, Collaboration, CreatorDealProfile
from ..models.automation import Notification
from ..models.social import SocialConnection
from ..models.user import User, utcnow
from ..security.permissions import require_role
from ..services import connection_service
from ..services.gemini_service import AIError, gemini
from ..services.rate_limit_service import enforce_user_ai_limit
from sqlalchemy.exc import IntegrityError

router = APIRouter(prefix="/api/brand", tags=["brand"])

BUSINESS_CONTENT_PLAYBOOKS: dict[str, dict] = {
    "fashion": {
        "label": "Fashion & Apparel",
        "recommended_formats": ["15s-30s GRWM (Get Ready With Me) Reels", "Outfit Transition Shorts", "Styling Lookbook Carousel"],
        "ideal_creators": "Fashion & lifestyle creators with strong Instagram Reels + YouTube Shorts reach and in-house video editing.",
        "suggested_min_followers": 500000,
        "suggested_min_views": 100000,
    },
    "skincare": {
        "label": "Skincare & Beauty",
        "recommended_formats": ["Morning/Night Routine Reels", "Before & After 30-Day Review", "Ingredient Breakdown Short"],
        "ideal_creators": "Beauty & skincare reviewers who shoot clean close-up video with trending audio and high comment engagement.",
        "suggested_min_followers": 250000,
        "suggested_min_views": 80000,
    },
    "tech": {
        "label": "Tech & Electronics",
        "recommended_formats": ["60s Hands-On Unboxing & Speed Test", "YouTube Deep-Dive Review", "Desk Setup Tour Reel"],
        "ideal_creators": "Tech reviewers & video editors with 100K+ average views on YouTube and Instagram.",
        "suggested_min_followers": 500000,
        "suggested_min_views": 150000,
    },
    "fitness": {
        "label": "Fitness & Nutrition",
        "recommended_formats": ["Workout Challenge Reel with Trending Beat", "Supplement / Gear Day-in-Life", "Transformation Story"],
        "ideal_creators": "Fitness coaches and athletes with high-retention Reels and active community Q&A.",
        "suggested_min_followers": 300000,
        "suggested_min_views": 100000,
    },
    "food": {
        "label": "Food & Beverage",
        "recommended_formats": ["ASMR Recipe / Taste Test Reel", "30s Quick Snack Hack", "Kitchen Unboxing"],
        "ideal_creators": "Food & lifestyle creators known for fast-cut vertical video editing and viral audio hooks.",
        "suggested_min_followers": 250000,
        "suggested_min_views": 100000,
    },
    "saas": {
        "label": "SaaS & B2B Software",
        "recommended_formats": ["LinkedIn Case Study & Workflow Post", "YouTube Product Walkthrough", "Productivity Tip Short"],
        "ideal_creators": "B2B educators, LinkedIn voices, and YouTube productivity creators.",
        "suggested_min_followers": 100000,
        "suggested_min_views": 50000,
    },
    "ecommerce": {
        "label": "D2C / E-commerce",
        "recommended_formats": ["Problem-Solution Hook Reel", "3 Reasons Why Short", "Customer Unboxing Mashup"],
        "ideal_creators": "High-converting UGC & mega-creators (1M+ followers, 100K+ views) with strong video editing skills.",
        "suggested_min_followers": 1000000,
        "suggested_min_views": 100000,
    },
}


class BrandProfileIn(BaseModel):
    brand_name: str = Field(min_length=1, max_length=120)
    business_type: Literal["fashion", "skincare", "tech", "fitness", "food", "saas", "ecommerce"]
    description: str = Field(min_length=1, max_length=600)
    target_audience: str = Field(min_length=1, max_length=200)
    goals: str = Field(min_length=1, max_length=300)
    budget: str = Field(min_length=1, max_length=60)
    website: str = Field(default="", max_length=250)

    @field_validator("brand_name", "description", "target_audience", "goals", "budget")
    @classmethod
    def require_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("This field cannot be blank.")
        return cleaned

    @field_validator("website")
    @classmethod
    def clean_website(cls, value: str) -> str:
        return value.strip()


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(default="", max_length=60)
    price: str = Field(default="", max_length=40)
    description: str = Field(default="", max_length=400)


class CampaignIn(BaseModel):
    title: str = Field(min_length=2, max_length=150)
    business_type: str = Field(default="ecommerce", max_length=60)
    objective: str = Field(default="Product Launch & Sales", max_length=200)
    budget: str = Field(default="", max_length=60)
    min_followers: int = Field(default=100000, ge=0)
    min_avg_views: int = Field(default=50000, ge=0)
    requires_video_editor: bool = True
    preferred_platform: str = Field(default="instagram", max_length=30)
    deliverables: str = Field(default="", max_length=400)


class CollaborationIn(BaseModel):
    creator_user_id: int | None = None
    creator_key: str = Field(default="", max_length=80)
    creator_name: str = Field(default="", max_length=120)
    creator_handle: str = Field(default="", max_length=120)
    creator_platform: str = Field(default="instagram", max_length=30)
    creator_followers: int = Field(default=0, ge=0)
    creator_avg_views: int = Field(default=0, ge=0)
    campaign_id: int | None = None
    offer_amount: str = Field(default="", max_length=60)
    message: str = Field(default="", max_length=600)


class CollaborationPatchIn(BaseModel):
    status: Literal["invited", "applied", "accepted", "declined", "withdrawn", "completed"]


class CampaignApplicationIn(BaseModel):
    message: str = Field(default="", max_length=600)


def _creator_metrics(profile: CreatorDealProfile | None) -> tuple[int | None, int | None, str]:
    if not profile:
        return None, None, "Not available"
    if profile.share_verified_metrics and (profile.verified_followers is not None or profile.verified_avg_views is not None):
        return profile.verified_followers, profile.verified_avg_views, "Verified"
    if profile.self_reported_followers is not None or profile.self_reported_avg_views is not None:
        return profile.self_reported_followers, profile.self_reported_avg_views, "Unverified"
    return None, None, "Not available"


def _collaboration_metrics_out(row: Collaboration) -> dict:
    # Older rows used zero as an unknown-value sentinel. Do not present those zeros as measured metrics.
    followers = row.creator_followers_shared
    avg_views = row.creator_avg_views_shared
    if followers is None and row.creator_followers > 0:
        followers = row.creator_followers
    if avg_views is None and row.creator_avg_views > 0:
        avg_views = row.creator_avg_views
    return {
        "creator_followers": followers,
        "creator_avg_views": avg_views,
        "creator_metrics_status": row.creator_metrics_status,
        "creator_metrics_source": row.creator_metrics_source or (
            "Self-reported by creator" if row.creator_metrics_status == "Unverified" else ""
        ),
        "creator_metrics_updated_at": row.creator_metrics_updated_at,
    }


def _playbook_for(business_type: str) -> dict:
    return BUSINESS_CONTENT_PLAYBOOKS.get(business_type, BUSINESS_CONTENT_PLAYBOOKS["ecommerce"])


@router.get("/profile")
def get_brand_profile(user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    profile = db.scalar(select(BrandProfile).where(BrandProfile.user_id == user.id))
    btype = profile.business_type if profile else "ecommerce"
    completed = bool(profile and (profile.onboarding_completed or profile.brand_name.strip()))
    return {
        "brand_name": profile.brand_name if profile else "",
        "business_type": btype,
        "description": profile.description if profile else "",
        "target_audience": profile.target_audience if profile else "",
        "goals": profile.goals if profile else "",
        "budget": profile.budget if profile else "",
        "website": profile.website if profile else "",
        "onboarding_completed": completed,
        "playbook": _playbook_for(btype),
    }


@router.put("/profile")
def upsert_brand_profile(data: BrandProfileIn, user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    profile = db.scalar(select(BrandProfile).where(BrandProfile.user_id == user.id))
    if not profile:
        profile = BrandProfile(user_id=user.id)
        db.add(profile)
    profile.brand_name = data.brand_name.strip()
    profile.business_type = data.business_type
    profile.description = data.description.strip()
    profile.target_audience = data.target_audience.strip()
    profile.goals = data.goals.strip()
    profile.budget = data.budget.strip()
    profile.website = data.website.strip()
    profile.onboarding_completed = True
    profile.updated_at = utcnow()
    db.commit()
    db.refresh(profile)
    return {
        "brand_name": profile.brand_name,
        "business_type": profile.business_type,
        "description": profile.description,
        "target_audience": profile.target_audience,
        "goals": profile.goals,
        "budget": profile.budget,
        "website": profile.website,
        "onboarding_completed": True,
        "playbook": _playbook_for(profile.business_type),
    }


def _require_brand_onboarded(db: Session, user: User) -> BrandProfile:
    profile = db.scalar(select(BrandProfile).where(BrandProfile.user_id == user.id))
    if not profile or not (profile.onboarding_completed or profile.brand_name.strip()):
        raise HTTPException(status_code=403, detail="Complete your brand onboarding profile first.")
    return profile


@router.post("/content-ideas")
def generate_brand_content_ideas(user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    profile = _require_brand_onboarded(db, user)
    products = db.scalars(select(BrandProduct).where(BrandProduct.user_id == user.id).order_by(BrandProduct.id.desc()).limit(10)).all()
    product_text = ", ".join(p.name for p in products) if products else profile.description
    try:
        enforce_user_ai_limit(db, user.id)
        gemini.check_rate_limit(user.id)
        result = gemini.generate_brand_content_ideas(
            brand_name=profile.brand_name,
            business_type=profile.business_type,
            products=product_text,
            target_audience=profile.target_audience,
            goals=profile.goals,
        )
    except AIError as err:
        raise HTTPException(status_code=err.status_code, detail=str(err))
    return {**result, "model": settings.gemini_model, "draft_only": True}


@router.get("/products")
def list_products(user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    items = db.scalars(select(BrandProduct).where(BrandProduct.user_id == user.id).order_by(BrandProduct.id.desc())).all()
    return [
        {"id": p.id, "name": p.name, "category": p.category, "price": p.price, "description": p.description, "created_at": p.created_at}
        for p in items
    ]


@router.post("/products", status_code=201)
def create_product(data: ProductIn, user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    _require_brand_onboarded(db, user)
    item = BrandProduct(
        user_id=user.id,
        name=data.name.strip(),
        category=data.category.strip(),
        price=data.price.strip(),
        description=data.description.strip(),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "name": item.name, "category": item.category, "price": item.price, "description": item.description, "created_at": item.created_at}


@router.delete("/products/{product_id}", status_code=204)
def delete_product(product_id: int, user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    item = db.scalar(select(BrandProduct).where(BrandProduct.id == product_id, BrandProduct.user_id == user.id))
    if not item:
        raise HTTPException(status_code=404, detail="Product not found.")
    db.delete(item)
    db.commit()


@router.get("/campaigns")
def list_campaigns(user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    rows = db.scalars(select(Campaign).where(Campaign.user_id == user.id).order_by(Campaign.id.desc())).all()
    return [
        {
            "id": c.id,
            "title": c.title,
            "business_type": c.business_type,
            "objective": c.objective,
            "budget": c.budget,
            "min_followers": c.min_followers,
            "min_avg_views": c.min_avg_views,
            "requires_video_editor": c.requires_video_editor,
            "preferred_platform": c.preferred_platform,
            "deliverables": c.deliverables,
            "status": c.status,
            "created_at": c.created_at,
        }
        for c in rows
    ]


@router.post("/campaigns", status_code=201)
def create_campaign(data: CampaignIn, user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    _require_brand_onboarded(db, user)
    row = Campaign(
        user_id=user.id,
        title=data.title.strip(),
        business_type=data.business_type.strip(),
        objective=data.objective.strip(),
        budget=data.budget.strip(),
        min_followers=data.min_followers,
        min_avg_views=data.min_avg_views,
        requires_video_editor=data.requires_video_editor,
        preferred_platform=data.preferred_platform.strip(),
        deliverables=data.deliverables.strip(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "title": row.title,
        "business_type": row.business_type,
        "objective": row.objective,
        "budget": row.budget,
        "min_followers": row.min_followers,
        "min_avg_views": row.min_avg_views,
        "requires_video_editor": row.requires_video_editor,
        "preferred_platform": row.preferred_platform,
        "deliverables": row.deliverables,
        "status": row.status,
        "created_at": row.created_at,
    }


@router.get("/campaigns/discover")
def discover_campaigns(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    campaigns = db.scalars(select(Campaign).where(Campaign.status == "active").order_by(Campaign.id.desc()).limit(100)).all()
    results = []
    for campaign in campaigns:
        brand = db.scalar(select(BrandProfile).where(BrandProfile.user_id == campaign.user_id))
        existing = db.scalar(select(Collaboration).where(
            Collaboration.campaign_id == campaign.id,
            Collaboration.creator_user_id == user.id,
            Collaboration.status.in_(ACTIVE_COLLABORATION_STATUSES),
        ))
        results.append({
            "id": campaign.id, "title": campaign.title, "brand_name": brand.brand_name if brand else "CreatorOS brand",
            "business_type": campaign.business_type, "objective": campaign.objective, "budget": campaign.budget,
            "min_followers": campaign.min_followers, "min_avg_views": campaign.min_avg_views,
            "requires_video_editor": campaign.requires_video_editor, "preferred_platform": campaign.preferred_platform,
            "deliverables": campaign.deliverables, "application_status": existing.status if existing else None,
        })
    return results


@router.post("/campaigns/{campaign_id}/apply", status_code=201)
def apply_to_campaign(campaign_id: int, data: CampaignApplicationIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    campaign = db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.status == "active"))
    if not campaign:
        raise HTTPException(status_code=404, detail="Active campaign not found.")
    profile = db.scalar(select(CreatorDealProfile).where(CreatorDealProfile.user_id == user.id))
    if not profile or not profile.open_to_deals or not profile.niche.strip():
        raise HTTPException(status_code=403, detail="Complete your creator deal profile, choose a niche, and opt in before applying.")
    followers, avg_views, metric_status = _creator_metrics(profile)
    if (
        (campaign.min_followers > 0 and (followers is None or followers < campaign.min_followers))
        or (campaign.min_avg_views > 0 and (avg_views is None or avg_views < campaign.min_avg_views))
    ):
        raise HTTPException(status_code=400, detail="Your shared profile metrics do not meet this campaign's minimums.")
    existing = db.scalar(select(Collaboration).where(
        Collaboration.campaign_id == campaign.id, Collaboration.creator_user_id == user.id,
        Collaboration.status.in_(ACTIVE_COLLABORATION_STATUSES),
    ))
    if existing:
        raise HTTPException(status_code=409, detail="You already have an active application or collaboration for this campaign.")
    row = Collaboration(
        seller_user_id=campaign.user_id, creator_user_id=user.id, campaign_id=campaign.id,
        creator_key=f"user:{user.id}", creator_name=user.name or "Creator", creator_platform=profile.verified_platform or campaign.preferred_platform,
        creator_followers=followers or 0, creator_avg_views=avg_views or 0,
        creator_followers_shared=followers, creator_avg_views_shared=avg_views,
        creator_metrics_source=profile.verified_source if metric_status == "Verified" else ("Self-reported by creator" if metric_status == "Unverified" else ""),
        creator_metrics_updated_at=profile.verified_at if metric_status == "Verified" else None,
        message=data.message.strip(), status="applied", creator_metrics_status=metric_status,
    )
    db.add(row)
    db.add(Notification(user_id=campaign.user_id, kind="collaboration_application", title="New campaign application", body=f"{user.name or 'A creator'} applied to {campaign.title}."))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="You already have an active application or collaboration for this campaign.") from exc
    db.refresh(row)
    return {"id": row.id, "campaign_id": campaign.id, "status": row.status, "creator_metrics_status": metric_status}


@router.delete("/campaigns/{campaign_id}", status_code=204)
def delete_campaign(campaign_id: int, user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    row = db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.user_id == user.id))
    if not row:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    db.delete(row)
    db.commit()


class CreatorDealProfileIn(BaseModel):
    open_to_deals: bool = False
    niche: str = Field(default="", max_length=60)
    language: str = Field(default="", max_length=60)
    location: str = Field(default="", max_length=80)
    bio: str = Field(default="", max_length=500)
    share_verified_metrics: bool = True
    self_reported_followers: int | None = Field(default=None, ge=0)
    self_reported_avg_views: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def require_niche_when_discoverable(self):
        if self.open_to_deals and not self.niche.strip():
            raise ValueError("Choose a niche before opting in to creator discovery.")
        return self


def _creator_profile_out(profile: CreatorDealProfile | None, connected_platforms: list[str]) -> dict:
    return {
        "open_to_deals": bool(profile.open_to_deals) if profile else False,
        "niche": profile.niche if profile else "",
        "language": profile.language if profile else "",
        "location": profile.location if profile else "",
        "bio": profile.bio if profile else "",
        "share_verified_metrics": bool(profile.share_verified_metrics) if profile else True,
        "verified_platform": profile.verified_platform if profile else "",
        "verified_followers": profile.verified_followers if profile else None,
        "verified_avg_views": profile.verified_avg_views if profile else None,
        "verified_source": profile.verified_source if profile else "",
        "verified_at": profile.verified_at if profile else None,
        "self_reported_followers": profile.self_reported_followers if profile else None,
        "self_reported_avg_views": profile.self_reported_avg_views if profile else None,
        "connected_platforms": connected_platforms,
    }


@router.get("/creator-profile")
def get_creator_deal_profile(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    profile = db.scalar(select(CreatorDealProfile).where(CreatorDealProfile.user_id == user.id))
    connected = [
        plat for plat in ("youtube", "instagram", "facebook", "linkedin")
        if connection_service.get_connection(db, user, plat) is not None
    ]
    return _creator_profile_out(profile, connected)


@router.put("/creator-profile")
def upsert_creator_deal_profile(
    data: CreatorDealProfileIn,
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    profile = db.scalar(select(CreatorDealProfile).where(CreatorDealProfile.user_id == user.id))
    if not profile:
        profile = CreatorDealProfile(user_id=user.id)
        db.add(profile)
    profile.open_to_deals = data.open_to_deals
    profile.niche = data.niche.strip().lower()
    profile.language = data.language.strip()
    profile.location = data.location.strip()
    profile.bio = data.bio.strip()
    profile.share_verified_metrics = data.share_verified_metrics
    profile.self_reported_followers = data.self_reported_followers
    profile.self_reported_avg_views = data.self_reported_avg_views
    profile.updated_at = utcnow()
    db.commit()
    db.refresh(profile)
    connected = [
        plat for plat in ("youtube", "instagram", "facebook", "linkedin")
        if connection_service.get_connection(db, user, plat) is not None
    ]
    return _creator_profile_out(profile, connected)


@router.post("/creator-profile/sync-verified")
def sync_verified_creator_metrics(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    """Fetch real metrics from a connected YouTube or Instagram account and store as Verified."""
    profile = db.scalar(select(CreatorDealProfile).where(CreatorDealProfile.user_id == user.id))
    if not profile:
        profile = CreatorDealProfile(user_id=user.id)
        db.add(profile)

    for plat in ("youtube", "instagram"):
        conn = connection_service.get_connection(db, user, plat)
        adapter = ADAPTERS.get(plat)
        if not conn or not adapter or not adapter.configured():
            continue
        try:
            token = connection_service.usable_token(db, conn, adapter)
            data = adapter.overview(token)
        except PlatformError as exc:
            raise HTTPException(status_code=502, detail=str(exc))

        if plat == "youtube":
            followers = (data.get("channel") or {}).get("subscribers")
            video_views = [v.get("views") for v in (data.get("videos") or []) if v.get("views") is not None]
            avg_views = int(sum(video_views) / len(video_views)) if video_views else None
            profile.verified_platform = "youtube"
            profile.verified_followers = followers
            profile.verified_avg_views = avg_views
            profile.verified_source = "YouTube Data API"
        else:
            followers = (data.get("profile") or {}).get("followers")
            profile.verified_platform = "instagram"
            profile.verified_followers = followers
            profile.verified_avg_views = None
            profile.verified_source = "Instagram Graph API"

        profile.verified_at = utcnow()
        profile.updated_at = utcnow()
        db.commit()
        db.refresh(profile)
        connected = [
            p for p in ("youtube", "instagram", "facebook", "linkedin")
            if connection_service.get_connection(db, user, p) is not None
        ]
        return _creator_profile_out(profile, connected)

    raise HTTPException(
        status_code=400,
        detail="Connect a YouTube or Instagram account first to sync verified metrics.",
    )


ACTIVE_COLLABORATION_STATUSES = ("invited", "applied", "accepted")


def _creator_search_page(
    db: Session, user: User, *, min_followers: int | None, min_views: int | None,
    niche: str, language: str, location: str, q: str, page: int, page_size: int,
) -> dict:
    """Query opted-in, complete creator profiles with database filters and stable pagination."""
    brand = _require_brand_onboarded(db, user)
    brand_niche = (brand.business_type or "").strip().casefold()
    opted_in = (User.role == "creator", CreatorDealProfile.open_to_deals.is_(True))
    has_niche = func.trim(func.coalesce(CreatorDealProfile.niche, "")) != ""
    opted_in_total = db.scalar(
        select(func.count(CreatorDealProfile.id)).join(User, User.id == CreatorDealProfile.user_id).where(*opted_in)
    ) or 0
    eligible_total = db.scalar(
        select(func.count(CreatorDealProfile.id)).join(User, User.id == CreatorDealProfile.user_id).where(*opted_in, has_niche)
    ) or 0
    incomplete_total = opted_in_total - eligible_total

    has_verified = and_(
        CreatorDealProfile.share_verified_metrics.is_(True),
        or_(CreatorDealProfile.verified_followers.is_not(None), CreatorDealProfile.verified_avg_views.is_not(None)),
    )
    has_unverified = and_(
        ~has_verified,
        or_(CreatorDealProfile.self_reported_followers.is_not(None), CreatorDealProfile.self_reported_avg_views.is_not(None)),
    )
    effective_followers = case(
        (has_verified, CreatorDealProfile.verified_followers),
        (has_unverified, CreatorDealProfile.self_reported_followers),
        else_=None,
    )
    effective_views = case(
        (has_verified, CreatorDealProfile.verified_avg_views),
        (has_unverified, CreatorDealProfile.self_reported_avg_views),
        else_=None,
    )
    query = select(CreatorDealProfile, User).join(User, User.id == CreatorDealProfile.user_id).where(*opted_in, has_niche)

    niche_filter = niche.strip().casefold()
    if niche_filter:
        query = query.where(func.lower(func.trim(CreatorDealProfile.niche)) == niche_filter)
    language_filter = language.strip()
    if language_filter:
        query = query.where(CreatorDealProfile.language.ilike(f"%{language_filter}%"))
    location_filter = location.strip()
    if location_filter:
        query = query.where(CreatorDealProfile.location.ilike(f"%{location_filter}%"))
    keyword = q.strip()
    if keyword:
        pattern = f"%{keyword}%"
        query = query.where(or_(
            User.name.ilike(pattern), CreatorDealProfile.bio.ilike(pattern),
            CreatorDealProfile.niche.ilike(pattern), CreatorDealProfile.language.ilike(pattern),
            CreatorDealProfile.location.ilike(pattern), CreatorDealProfile.verified_platform.ilike(pattern),
        ))
    if min_followers is not None:
        query = query.where(effective_followers.is_not(None), effective_followers >= min_followers)
    if min_views is not None:
        query = query.where(effective_views.is_not(None), effective_views >= min_views)

    niche_score = case(
        (func.lower(func.trim(CreatorDealProfile.niche)) == brand_niche, 30),
        else_=10,
    )
    metric_score = case((has_verified, 20), (has_unverified, 5), else_=0)
    language_score = case((func.trim(func.coalesce(CreatorDealProfile.language, "")) != "", 5), else_=0)
    location_score = case((func.trim(func.coalesce(CreatorDealProfile.location, "")) != "", 5), else_=0)
    match_score = 40 + niche_score + metric_score + language_score + location_score
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(
        query.order_by(match_score.desc(), User.id.asc())
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    page_user_ids = [creator.id for _, creator in rows]
    connected_by_user: dict[int, list[str]] = {user_id: [] for user_id in page_user_ids}
    if page_user_ids:
        connections = db.execute(select(SocialConnection.user_id, SocialConnection.platform).where(
            SocialConnection.user_id.in_(page_user_ids)
        )).all()
        for user_id, platform in connections:
            connected_by_user[user_id].append(platform)

    items = []
    for profile, creator in rows:
        verified = bool(profile.share_verified_metrics and (
            profile.verified_followers is not None or profile.verified_avg_views is not None
        ))
        unverified = not verified and (
            profile.self_reported_followers is not None or profile.self_reported_avg_views is not None
        )
        if verified:
            followers, avg_views = profile.verified_followers, profile.verified_avg_views
            metrics_status, metrics_source, metrics_date = "Verified", profile.verified_source, profile.verified_at
        elif unverified:
            followers, avg_views = profile.self_reported_followers, profile.self_reported_avg_views
            metrics_status, metrics_source, metrics_date = "Unverified", "Self-reported by creator", None
        else:
            followers, avg_views = None, None
            metrics_status, metrics_source, metrics_date = "Not available", "", None

        score = 40 + (30 if profile.niche.casefold() == brand_niche else 10)
        reasons = [f"Matches your {brand_niche} business niche" if profile.niche.casefold() == brand_niche else f"Active in {profile.niche}"]
        if verified:
            reasons.append(f"Verified metrics from {metrics_source}")
        elif unverified:
            reasons.append("Self-reported (unverified) metrics")
        if profile.language:
            score += 5
            reasons.append(f"Language: {profile.language}")
        if profile.location:
            score += 5
            reasons.append(f"Location: {profile.location}")
        score += 20 if verified else 5 if unverified else 0
        items.append({
            "creator_user_id": creator.id,
            "creator_key": f"user:{creator.id}",
            "name": creator.name or "Creator",
            "niche": profile.niche or "Not available",
            "language": profile.language or "Not available",
            "location": profile.location or "Not available",
            "platform": profile.verified_platform if verified else "Not available",
            "connected_platforms": sorted(connected_by_user.get(creator.id, [])) if profile.share_verified_metrics else [],
            "bio": profile.bio or "",
            "followers": followers,
            "avg_views": avg_views,
            "metrics_status": metrics_status,
            "metrics_source": metrics_source,
            "verified_at": metrics_date,
            "match_score": min(score, 99),
            "match_reasons": reasons,
        })
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": (total + page_size - 1) // page_size,
        "eligible_total": eligible_total,
        "incomplete_profile_total": incomplete_total,
    }


@router.get("/creators/search")
def search_creator_directory(
    min_followers: int | None = Query(default=None, ge=0),
    min_views: int | None = Query(default=None, ge=0),
    niche: str = Query(default="", max_length=60),
    language: str = Query(default="", max_length=60),
    location: str = Query(default="", max_length=80),
    q: str = Query(default="", max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(require_role("seller")),
    db: Session = Depends(get_db),
):
    return _creator_search_page(
        db, user, min_followers=min_followers, min_views=min_views,
        niche=niche, language=language, location=location, q=q, page=page, page_size=page_size,
    )


@router.get("/creators")
def discover_creators(
    min_followers: int | None = Query(default=None, ge=0),
    min_views: int | None = Query(default=None, ge=0),
    niche: str = Query(default="", max_length=60),
    language: str = Query(default="", max_length=60),
    location: str = Query(default="", max_length=80),
    user: User = Depends(require_role("seller")),
    db: Session = Depends(get_db),
):
    """Legacy array response retained for existing clients; new UI uses the paginated search endpoint."""
    return _creator_search_page(
        db, user, min_followers=min_followers, min_views=min_views,
        niche=niche, language=language, location=location, q="", page=1, page_size=500,
    )["items"]


@router.get("/collaborations")
def list_collaborations(user: User = Depends(require_role("creator", "seller")), db: Session = Depends(get_db)):
    if user.role == "seller":
        rows = db.scalars(select(Collaboration).where(Collaboration.seller_user_id == user.id).order_by(Collaboration.id.desc())).all()
    else:
        rows = db.scalars(select(Collaboration).where(Collaboration.creator_user_id == user.id).order_by(Collaboration.id.desc())).all()
    campaign_ids = {r.campaign_id for r in rows if r.campaign_id is not None}
    campaign_titles = {c.id: c.title for c in db.scalars(select(Campaign).where(Campaign.id.in_(campaign_ids))).all()} if campaign_ids else {}
    return [
        {
            "id": r.id,
            "seller_user_id": r.seller_user_id,
            "creator_user_id": r.creator_user_id,
            "campaign_id": r.campaign_id,
            "campaign_title": campaign_titles.get(r.campaign_id, ""),
            "creator_key": r.creator_key,
            "creator_name": r.creator_name,
            "creator_handle": r.creator_handle,
            "creator_platform": r.creator_platform,
            **_collaboration_metrics_out(r),
            "offer_amount": r.offer_amount,
            "message": r.message,
            "status": r.status,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/collaborations", status_code=201)
def create_collaboration(data: CollaborationIn, user: User = Depends(require_role("seller")), db: Session = Depends(get_db)):
    _require_brand_onboarded(db, user)
    if data.creator_user_id is None:
        raise HTTPException(
            status_code=400,
            detail="Cannot create collaboration: selected creator is not linked to a CreatorOS user account.",
        )
    creator_user = db.get(User, data.creator_user_id)
    if not creator_user or creator_user.role != "creator":
        raise HTTPException(
            status_code=400,
            detail="Selected creator account does not exist or does not have the creator role.",
        )

    campaign = None
    if data.campaign_id is not None:
        campaign = db.scalar(select(Campaign).where(Campaign.id == data.campaign_id, Campaign.user_id == user.id, Campaign.status == "active"))
        if not campaign:
            raise HTTPException(status_code=404, detail="Active campaign not found.")
    profile = db.scalar(select(CreatorDealProfile).where(CreatorDealProfile.user_id == creator_user.id))
    if not profile or not profile.open_to_deals or not profile.niche.strip():
        raise HTTPException(status_code=403, detail="Selected creator is not currently eligible for discovery invitations.")
    followers, avg_views, metric_status = _creator_metrics(profile)
    if campaign and (
        (campaign.min_followers > 0 and (followers is None or followers < campaign.min_followers))
        or (campaign.min_avg_views > 0 and (avg_views is None or avg_views < campaign.min_avg_views))
    ):
        raise HTTPException(status_code=400, detail="The selected creator's shared metrics do not meet this campaign's minimums.")

    active_invitation = select(Collaboration.id).where(
        Collaboration.seller_user_id == user.id,
        Collaboration.creator_user_id == creator_user.id,
        Collaboration.status.in_(ACTIVE_COLLABORATION_STATUSES),
    )
    active_invitation = active_invitation.where(
        Collaboration.campaign_id.is_(None) if campaign is None else Collaboration.campaign_id == campaign.id
    )
    if db.scalar(active_invitation.limit(1)) is not None:
        raise HTTPException(status_code=409, detail="An active invitation or collaboration already exists for this creator and campaign.")

    row = Collaboration(
        seller_user_id=user.id,
        creator_user_id=creator_user.id,
        campaign_id=campaign.id if campaign else None,
        creator_key=f"user:{creator_user.id}",
        creator_name=creator_user.name or "Creator",
        creator_handle="",
        creator_platform=profile.verified_platform or (campaign.preferred_platform if campaign else data.creator_platform.strip()),
        creator_followers=followers or 0,
        creator_avg_views=avg_views or 0,
        creator_followers_shared=followers,
        creator_avg_views_shared=avg_views,
        creator_metrics_status=metric_status,
        creator_metrics_source=profile.verified_source if metric_status == "Verified" else ("Self-reported by creator" if metric_status == "Unverified" else ""),
        creator_metrics_updated_at=profile.verified_at if metric_status == "Verified" else None,
        offer_amount=data.offer_amount.strip(),
        message=data.message.strip(),
        status="invited",
    )
    db.add(row)
    db.add(Notification(
        user_id=creator_user.id, kind="collaboration_invite", title="New brand invitation",
        body="You have a new collaboration invitation from a CreatorOS brand.",
    ))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An active invitation or collaboration already exists for this creator and campaign.") from exc
    db.refresh(row)
    return {
        "id": row.id,
        "seller_user_id": row.seller_user_id,
        "creator_user_id": row.creator_user_id,
        "campaign_id": row.campaign_id,
        "creator_key": row.creator_key,
        "creator_name": row.creator_name,
        "creator_handle": row.creator_handle,
        "creator_platform": row.creator_platform,
        **_collaboration_metrics_out(row),
        "offer_amount": row.offer_amount,
        "message": row.message,
        "status": row.status,
        "created_at": row.created_at,
    }


@router.patch("/collaborations/{collab_id}")
def update_collaboration(collab_id: int, data: CollaborationPatchIn, user: User = Depends(require_role("creator", "seller")), db: Session = Depends(get_db)):
    row = db.get(Collaboration, collab_id)
    if not row:
        raise HTTPException(status_code=404, detail="Collaboration not found.")
    if user.role == "seller":
        if row.seller_user_id != user.id:
            raise HTTPException(status_code=403, detail="Not authorized.")
        if row.status == "applied" and data.status in ("accepted", "declined"):
            notification_user_id = row.creator_user_id
            notification_kind = "campaign_app_response"
            notification_title = "Campaign application reviewed"
        elif row.status == "accepted" and data.status == "completed":
            notification_user_id = row.creator_user_id
            notification_kind = "collaboration_completed"
            notification_title = "Collaboration marked complete"
        else:
            raise HTTPException(status_code=409, detail="Sellers can review applications or complete accepted collaborations.")
    elif row.creator_user_id is None or row.creator_user_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized.")
    else:
        if row.status == "invited" and data.status in ("accepted", "declined"):
            notification_title = "Creator responded to an invitation"
        elif row.status == "applied" and data.status == "withdrawn":
            notification_title = "Creator withdrew a campaign application"
        else:
            raise HTTPException(status_code=409, detail="Creators can respond to invitations or withdraw pending applications.")
        notification_user_id = row.seller_user_id
        notification_kind = "collaboration_response"
    was_application = row.status == "applied"
    row.status = data.status
    db.add(Notification(
        user_id=notification_user_id, kind=notification_kind, title=notification_title,
        body=(f"{row.creator_name} {data.status} the campaign application." if was_application else f"{row.creator_name} {data.status} your collaboration invitation."),
    ))
    db.commit()
    return {"id": row.id, "status": row.status}
