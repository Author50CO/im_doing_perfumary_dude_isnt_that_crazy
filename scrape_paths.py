"""Relocatable storage layout for standalone and portable scraper folders."""
from pathlib import Path

SCRIPTS=Path(__file__).resolve().parent
PORTABLE=SCRIPTS.name.lower()=='scrapers' and (SCRIPTS.parent/'perfumery_scrape_bundle.json').is_file()
ROOT=SCRIPTS.parent if PORTABLE else SCRIPTS
DATABASE=ROOT/'ingredient_catalogue.sqlite' if PORTABLE else ROOT/'data/ingredient_catalogue.sqlite'
FRATER_CACHE=ROOT/'database/fraterworks' if PORTABLE else ROOT/'tmp/catalogue/details'
TGSC_CACHE=ROOT/'database/tgsc' if PORTABLE else ROOT/'tmp/catalogue/tgsc'
LADANON_ARCHIVE=ROOT/'database/ladanon' if PORTABLE else ROOT/'tmp/ladanon_archive/ladanon_archive'
CHROME_HELPER=SCRIPTS/'chrome_extension' if PORTABLE else ROOT/'ladanon_chrome_helper'
