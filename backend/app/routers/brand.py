"""Brand / Product Seller endpoints: business profile, products, campaigns, creator matching & collaborations."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..integrations.base import PlatformError
from ..integrations.registry import ADAPTERS
from ..models.brand import BrandProduct, BrandProfile, Campaign, Collaboration, CreatorDealProfile
from ..models.user import User, utcnow
from ..security.permissions import require_role
from ..services import connection_service
from ..services.gemini_service import AIError, gemini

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
    creator_key: str = Field(min_length=1, max_length=80)
    creator_name: str = Field(min_length=1, max_length=120)
    creator_handle: str = Field(default="", max_length=120)
    creator_platform: str = Field(default="instagram", max_length=30)
    creator_followers: int = Field(default=0, ge=0)
    creator_avg_views: int = Field(default=0, ge=0)
    campaign_id: int | None = None
    offer_amount: str = Field(default="", max_length=60)
    message: str = Field(default="", max_length=600)


class CollaborationPatchIn(BaseModel):
    status: Literal["invited", "accepted", "declined", "completed"]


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


@router.get("/creators")
def discover_creators(
    min_followers: int | None = Query(default=None, ge=0),
    min_views: int | None = Query(default=None, ge=0),
    niche: str = Query(default=""),
    language: str = Query(default=""),
    location: str = Query(default=""),
    user: User = Depends(require_role("seller")),
    db: Session = Depends(get_db),
):
    """Discover opted-in creators using seller-defined filters, verified/unverified labels, and match reasons."""
    brand = _require_brand_onboarded(db, user)
    brand_niche = (brand.business_type or "").strip().lower()

    rows = db.execute(
        select(CreatorDealProfile, User)
        .join(User, User.id == CreatorDealProfile.user_id)
        .where(User.role == "creator", CreatorDealProfile.open_to_deals.is_(True))
    ).all()

    niche_f = niche.strip().lower()
    lang_f = language.strip().lower()
    loc_f = location.strip().lower()

    results = []
    for prof, creator in rows:
        if niche_f and (prof.niche or "").lower() != niche_f:
            continue
        if lang_f and lang_f not in (prof.language or "").lower():
            continue
        if loc_f and loc_f not in (prof.location or "").lower():
            continue

        use_verified = bool(prof.share_verified_metrics and (prof.verified_followers is not None or prof.verified_avg_views is not None))
        if use_verified:
            followers = prof.verified_followers
            avg_views = prof.verified_avg_views
            metrics_status = "Verified"
            metrics_source = prof.verified_source
            metrics_date = prof.verified_at
        elif prof.self_reported_followers is not None or prof.self_reported_avg_views is not None:
            followers = prof.self_reported_followers
            avg_views = prof.self_reported_avg_views
            metrics_status = "Unverified"
            metrics_source = "Self-reported by creator"
            metrics_date = None
        else:
            followers = None
            avg_views = None
            metrics_status = "Not available"
            metrics_source = ""
            metrics_date = None

        if min_followers is not None and (followers is None or followers < min_followers):
            continue
        if min_views is not None and (avg_views is None or avg_views < min_views):
            continue

        score = 40
        reasons: list[str] = []
        if brand_niche and (prof.niche or "").lower() == brand_niche:
            score += 30
            reasons.append(f"Matches your {brand_niche} business niche")
        elif prof.niche:
            score += 10
            reasons.append(f"Active in {prof.niche}")

        if metrics_status == "Verified":
            score += 20
            reasons.append(f"Verified metrics from {metrics_source}")
        elif metrics_status == "Unverified":
            score += 5
            reasons.append("Self-reported (unverified) metrics")

        if prof.language:
            score += 5
            reasons.append(f"Language: {prof.language}")
        if prof.location:
            score += 5
            reasons.append(f"Location: {prof.location}")
        if not reasons:
            reasons.append("Opted in to brand deals")

        results.append({
            "creator_user_id": creator.id,
            "creator_key": f"user:{creator.id}",
            "name": creator.name,
            "niche": prof.niche or "Not available",
            "language": prof.language or "Not available",
            "location": prof.location or "Not available",
            "platform": prof.verified_platform or "Not available",
            "bio": prof.bio,
            "followers": followers,
            "avg_views": avg_views,
            "metrics_status": metrics_status,
            "metrics_source": metrics_source,
            "verified_at": metrics_date,
            "match_score": min(score, 99),
            "match_reasons": reasons,
        })

    results.sort(key=lambda x: x["match_score"], reverse=True)
    return results


@router.get("/collaborations")
def list_collaborations(user: User = Depends(require_role("creator", "seller")), db: Session = Depends(get_db)):
    if user.role == "seller":
        rows = db.scalars(select(Collaboration).where(Collaboration.seller_user_id == user.id).order_by(Collaboration.id.desc())).all()
    else:
        rows = db.scalars(select(Collaboration).where(Collaboration.creator_user_id == user.id).order_by(Collaboration.id.desc())).all()
    return [
        {
            "id": r.id,
            "seller_user_id": r.seller_user_id,
            "creator_user_id": r.creator_user_id,
            "campaign_id": r.campaign_id,
            "creator_key": r.creator_key,
            "creator_name": r.creator_name,
            "creator_handle": r.creator_handle,
            "creator_platform": r.creator_platform,
            "creator_followers": r.creator_followers,
            "creator_avg_views": r.creator_avg_views,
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

    row = Collaboration(
        seller_user_id=user.id,
        creator_user_id=creator_user.id,
        campaign_id=data.campaign_id,
        creator_key=data.creator_key.strip(),
        creator_name=data.creator_name.strip(),
        creator_handle=data.creator_handle.strip(),
        creator_platform=data.creator_platform.strip(),
        creator_followers=data.creator_followers,
        creator_avg_views=data.creator_avg_views,
        offer_amount=data.offer_amount.strip(),
        message=data.message.strip(),
        status="invited",
    )
    db.add(row)
    db.commit()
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
        "creator_followers": row.creator_followers,
        "creator_avg_views": row.creator_avg_views,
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
    elif row.creator_user_id is None or row.creator_user_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized.")
    row.status = data.status
    db.commit()
    return {"id": row.id, "status": row.status}
