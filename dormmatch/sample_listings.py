"""Sample dormitory listings in a Philippine setting, following the new ERD.

Used by `reset_listings` (fresh start) and `seed_demo` (empty databases).
Owners and listings are fictional. Photos come from static/images: one cover
and three gallery shots per room.

`chain_dorm_id` is each dorm's ID on the testnet contract. Dorms are listed
on-chain in this order, so IDs run 1..N on a freshly deployed contract
(see blockchain/deployments/testnet.json).
"""
from decimal import Decimal

from django.conf import settings
from django.core.files import File
from django.utils import timezone

from .models import DormAccommodation, DormitoryImage, LandOwner

OWNERS = {
    "villanueva": {
        "owner_type": "individual", "first_name": "Ma. Teresa", "middle_initial": "R", "last_name": "Villanueva",
        "email": "tess.villanueva@casaverde.example", "contact_number": "09171230451",
        "address": "1145 P. Noval St., Sampaloc, Manila", "is_verified": True,
        "bio": "Retired public school teacher who has hosted UST students in her family's Sampaloc home since 2009.",
    },
    "lumina": {
        "owner_type": "company", "business_name": "Lumina Living Spaces Inc.",
        "first_name": "Rafael", "middle_initial": "G", "last_name": "Mendoza",
        "email": "leasing@lumina.example", "contact_number": "09189876520",
        "address": "Unit 2B, 304 Katipunan Ave., Loyola Heights, Quezon City", "is_verified": True,
        "bio": "Manages furnished student units along Katipunan, with 24/7 security and on-site staff.",
    },
    "delacruz": {
        "owner_type": "individual", "first_name": "Ernesto", "middle_initial": "B", "last_name": "Dela Cruz",
        "suffix": "Sr", "email": "ernie.delacruz@taftstudenthub.example", "contact_number": "09201114782",
        "address": "2401 Leon Guinto St., Malate, Manila", "is_verified": False,
        "bio": "Family-run boarding house a short walk from Taft Avenue universities.",
    },
    "bahay": {
        "owner_type": "company", "business_name": "Bahay Diliman Co-Living",
        "first_name": "Carmela", "middle_initial": "A", "last_name": "Reyes",
        "email": "hello@bahaydiliman.example", "contact_number": "09175550317",
        "address": "87 Maginhawa St., Teachers Village East, Quezon City", "is_verified": True,
        "bio": "Pod-style co-living for UP Diliman students and young professionals.",
    },
}

DORMS = [
    {
        "chain_dorm_id": 1, "owner": "villanueva", "photos": "class-a-solo",
        "dorm_name": "Casa Verde Studio", "room_type": "Solo", "resident_capacity": 1, "gender_policy": "All",
        "dorm_loc": "P. Noval St., Sampaloc, Manila (5-min walk to UST)",
        "price": "9500.00", "price_xlm": "1.5",
        "description": (
            "A bright private studio with a double bed, built-in bookshelf and lounge corner. "
            "Air-conditioned, with fibre Wi-Fi, a private bathroom and sub-metered electricity. "
            "Quiet house rules and an 11 PM gate curfew. One month advance and one month deposit."
        ),
    },
    {
        "chain_dorm_id": 2, "owner": "lumina", "photos": "class-b-solo",
        "dorm_name": "Lumina Loft 5F", "room_type": "Solo", "resident_capacity": 1, "gender_policy": "Women",
        "dorm_loc": "Katipunan Ave., Loyola Heights, Quezon City (near Ateneo and Miriam)",
        "price": "11000.00", "price_xlm": "2",
        "description": (
            "A sunny fifth-floor room for female residents, with a loft bed, sofa, study desk and wardrobe. "
            "Building has 24/7 security, card access, a shared kitchen and weekly cleaning. "
            "Electricity and water included up to a monthly cap."
        ),
    },
    {
        "chain_dorm_id": 3, "owner": "delacruz", "photos": "class-a-shared",
        "dorm_name": "Taft Hub Room 304", "room_type": "Shared", "resident_capacity": 4, "gender_policy": "Men",
        "dorm_loc": "Leon Guinto St., Malate, Manila (near DLSU and St. Scholastica's)",
        "price": "5500.00", "price_xlm": "0.75",
        "description": (
            "A four-bed room for male students with two bunk beds, individual lockers, a long study table "
            "and a shared fridge. Air-conditioned with Wi-Fi; laundry area on the roof deck. "
            "Rent is per bed, per month."
        ),
    },
    {
        "chain_dorm_id": 4, "owner": "bahay", "photos": "class-b-shared",
        "dorm_name": "Maginhawa Pods A", "room_type": "Shared", "resident_capacity": 4, "gender_policy": "All",
        "dorm_loc": "Maginhawa St., Teachers Village East, Quezon City (jeep to UP Diliman)",
        "price": "4200.00", "price_xlm": "0.5",
        "description": (
            "Four private sleeping pods with blackout curtains, reading lights and power outlets, "
            "in a quiet air-conditioned room. Shared bathrooms and a co-working lounge downstairs. "
            "Rent is per pod, per month."
        ),
    },
]


def _photo_paths(stem):
    """Cover plus three gallery shots, e.g. class-a-solo.jpg and class-a-solo-1..3.*"""
    images = settings.BASE_DIR / "static" / "images"
    cover = next(images.glob(f"{stem}.*"))
    gallery = [next(images.glob(f"{stem}-{i}.*")) for i in (1, 2, 3)]
    return cover, gallery


def create_listings(stdout=None, with_photos=True):
    """Create the sample owners and dorms. Returns {dorm_name: dorm}."""
    owners = {}
    for key, data in OWNERS.items():
        owner = LandOwner(**data)
        if owner.is_verified:
            owner.verified_at = timezone.now()
        owner.full_clean()  # same validators as the admin form
        owner.save()
        owners[key] = owner

    dorms = {}
    for data in DORMS:
        data = dict(data)
        owner = owners[data.pop("owner")]
        stem = data.pop("photos")
        data["price"] = Decimal(data["price"])
        data["price_xlm"] = Decimal(data["price_xlm"])
        dorm = DormAccommodation(**data, owner=owner)
        dorm.full_clean(exclude=["image"])
        dorm.save()
        if with_photos:
            cover, gallery = _photo_paths(stem)
            with open(cover, "rb") as fh:
                dorm.image.save(cover.name, File(fh), save=True)
            for order, path in enumerate(gallery, start=1):
                with open(path, "rb") as fh:
                    photo = DormitoryImage(dorm=dorm, sort_order=order)
                    photo.image.save(path.name, File(fh), save=True)
        dorms[dorm.dorm_name] = dorm
        if stdout:
            stdout.write(f"Created dorm #{dorm.chain_dorm_id} {dorm.dorm_name} ({owner})")
    return dorms
