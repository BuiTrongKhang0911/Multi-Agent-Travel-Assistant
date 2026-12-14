"""Prepare geographic indexes in the configured MongoDB, then sync Typesense."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.repositories.poi_search import prepare_geography
from app.repositories.pois import poi_repository
from app.repositories.typesense_search import rebuild


def main():
    repo = poi_repository()
    repo.exists()
    print('Geocoded POIs:', prepare_geography(repo.collection))
    print('Indexed POIs:', rebuild(repo))


if __name__ == '__main__':
    main()
