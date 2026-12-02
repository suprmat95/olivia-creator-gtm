import pytest

from gtm import config
from gtm.agency import bio_rules
from gtm.lang import language

CFG = config.load()
KEYWORDS = CFG.agency.management_keywords
PROVIDERS = CFG.agency.personal_email_providers
LD = CFG.filters.language_detection


def lang(text):
    return language(text, min_chars=LD.min_chars, min_prob=LD.min_prob)


# --- lingua ---


@pytest.mark.parametrize(
    "text",
    [
        "Oggi vi porto la mia colazione proteica preferita, pronta in cinque minuti #ricettefit",
        "Meal prep della settimana: pollo, riso basmati e verdure grigliate per tutti i pranzi",
        "Ecco come organizzo la spesa per restare in deficit senza rinunciare alla pizza 🍕",
    ],
)
def test_italian_text_is_italian(text):
    assert lang(text) == "it"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (
            "Hoy os enseño mi desayuno favorito para mantener el déficit calórico sin pasar hambre",
            "es",
        ),
        ("My weekly meal prep: chicken, rice and roasted veggies for every single lunch", "en"),
        ("Une journée dans mon assiette, avec des recettes simples et gourmandes pour tous", "fr"),
    ],
)
def test_foreign_text_is_foreign(text, code):
    assert lang(text) == code


@pytest.mark.parametrize("text", ["🍳🥑💪 #ricettefit #mealprep @amica", "Buongiorno!", "", None])
def test_short_or_symbol_only_text_is_uncertain(text):
    assert lang(text) is None


# --- parola di management + contatto ---


@pytest.mark.parametrize(
    ("bio", "contact"),
    [
        ("Ricette fit 🍳\nMgmt: @stelle.agency", "@stelle.agency"),
        ("📩 Management ➡️ info@agenziastelle.it", "info@agenziastelle.it"),
        ("Booking & collab: @talent_hub_milano", "@talent_hub_milano"),
        ("Managed by @brightcreators", "@brightcreators"),
    ],
)
def test_management_word_followed_by_contact(bio, contact):
    assert contact in [c for _, c in bio_rules.management_contacts(bio, "marta.fit", KEYWORDS)]


@pytest.mark.parametrize(
    "bio",
    [
        "Talent show addicted, ricette fit ogni giorno",  # nessun contatto
        "Management in vacanza\n📩 collab@gmail.com",  # contatto su un'altra riga
        "Booking: @marta.fit",  # il contatto è il creator stesso
        "Per collaborazioni scrivi a marta@gmail.com",  # nessuna parola di management
        "Studentessa di management, adoro cucinare",  # parola senza contatto
    ],
)
def test_no_management_contact(bio):
    assert bio_rules.management_contacts(bio, "marta.fit", KEYWORDS) == []


# --- provider personali ---


@pytest.mark.parametrize("email", ["marta@gmail.com", "ricette@libero.it", "Io@Hotmail.IT"])
def test_personal_provider(email):
    assert bio_rules.is_personal(email.lower(), PROVIDERS)


@pytest.mark.parametrize("email", ["info@agenziastelle.it", "marta@martafit.it", "a@gmail.co"])
def test_not_personal_provider(email):
    assert not bio_rules.is_personal(email, PROVIDERS)


# --- dominio del creator ---


@pytest.mark.parametrize(
    ("dom", "handle", "name", "site"),
    [
        ("martafit.it", "marta.fit", "Marta Rossi", None),
        ("studio.giuliafit.com", "giulia_fit", None, None),
        ("rossinutrizione.it", "dott.ssa.n", "Elena Rossinutrizione", None),
        ("miosito.it", "chef_luca", "Luca", "https://www.miosito.it/ricette"),
    ],
)
def test_domain_belongs_to_creator(dom, handle, name, site):
    assert bio_rules.own_domain(dom, handle, name, site)


@pytest.mark.parametrize(
    ("dom", "handle", "name", "site"),
    [
        ("agenziastelle.it", "marta.fit", "Marta Rossi", None),
        ("talenthub.com", "giulia_fit", "Giulia Bianchi", "https://linktr.ee/giulia_fit"),
        ("fit.it", "marta.fit", "Marta", None),  # etichetta troppo corta per contare
    ],
)
def test_domain_not_of_creator(dom, handle, name, site):
    assert not bio_rules.own_domain(dom, handle, name, site)


# --- menzioni e account da agenzia ---


def test_mentions_skip_emails_and_own_handle():
    bio = "Ricette con @amica.chef 💛 info@agenzia.it @marta.fit @Brand_IT."
    assert bio_rules.mentions(bio, "marta.fit") == ["amica.chef", "brand_it"]


@pytest.mark.parametrize(
    ("category", "bio"),
    [
        ("Talent Agent", "Milano"),
        (None, "Influencer management agency based in Milan"),
        ("Brand", "Scopri i nostri talent ✨"),
    ],
)
def test_agency_account(category, bio):
    assert bio_rules.account_is_agency(category, bio, CFG.agency)[0]


@pytest.mark.parametrize(
    ("category", "bio"),
    [
        ("Clothing (Brand)", "Activewear made in Italy"),
        ("Personal blog", "Mamma, sposa di @marco, ricette fit"),
        (None, None),
    ],
)
def test_not_agency_account(category, bio):
    assert not bio_rules.account_is_agency(category, bio, CFG.agency)[0]
