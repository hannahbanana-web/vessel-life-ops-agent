"""
Booking integrations for the Life Ops Agent.
Handles hotel search, restaurant search, and general booking lookups.
Uses free/public APIs where possible, with fallback to web search.
"""

import os
import json
import logging
import requests

logger = logging.getLogger(__name__)


def search_hotels(location, checkin, checkout, guests=2, budget_max=None):
    """
    Search for hotels near a location.
    Uses Google Places API if configured, otherwise returns structured search suggestions.
    """
    google_key = os.environ.get("GOOGLE_PLACES_API_KEY")

    if google_key:
        return _google_places_hotel_search(location, checkin, checkout, guests, budget_max, google_key)

    # Fallback: return a structured prompt for Claude to work with
    return {
        "source": "suggestion",
        "message": f"No hotel API configured. Here's what I'd search for:",
        "search_query": f"hotels near {location} {checkin} to {checkout} {guests} guests",
        "suggestion": "I can search the web for options. Want me to look up hotels and give you top picks?",
        "manual_sites": [
            f"https://www.google.com/travel/hotels?q={location.replace(' ', '+')}",
            f"https://www.booking.com/searchresults.html?ss={location.replace(' ', '+')}",
        ],
    }


def search_restaurants(location, cuisine=None, price_level=None, date=None, time=None, party_size=2):
    """
    Search for restaurants near a location.
    Uses Google Places API if configured, otherwise returns structured suggestions.
    """
    google_key = os.environ.get("GOOGLE_PLACES_API_KEY")

    if google_key:
        return _google_places_restaurant_search(location, cuisine, price_level, google_key)

    # Fallback
    query_parts = ["restaurants", f"near {location}"]
    if cuisine:
        query_parts.insert(0, cuisine)
    if price_level:
        query_parts.append(f"{'fine dining' if price_level == '$$$$' else 'mid-range' if price_level in ['$$', '$$$'] else 'casual'}")

    return {
        "source": "suggestion",
        "message": f"No restaurant API configured.",
        "search_query": " ".join(query_parts),
        "suggestion": "I can search the web for restaurant options. Want me to find the best spots?",
        "manual_sites": [
            f"https://www.opentable.com/s?term={location.replace(' ', '+')}",
            f"https://www.google.com/maps/search/restaurants+{location.replace(' ', '+')}",
        ],
    }


def search_workout_classes(location, workout_type=None, date=None, time=None):
    """
    Search for workout classes/gyms near a location.
    """
    query_parts = [workout_type or "gym", "near", location]
    if date:
        query_parts.append(f"classes {date}")

    return {
        "source": "suggestion",
        "search_query": " ".join(query_parts),
        "suggestion": f"I'll search for {workout_type or 'workout'} options near {location}.",
        "manual_sites": [
            f"https://www.google.com/maps/search/{'+'.join(query_parts)}",
            f"https://www.classpass.com/search/{location.replace(' ', '-')}",
        ],
    }


def _google_places_hotel_search(location, checkin, checkout, guests, budget_max, api_key):
    """Search hotels via Google Places API."""
    try:
        # First, geocode the location
        geocode_url = "https://maps.googleapis.com/maps/api/geocode/json"
        geo_resp = requests.get(geocode_url, params={"address": location, "key": api_key})
        geo_data = geo_resp.json()

        if not geo_data.get("results"):
            return {"error": f"Could not find location: {location}"}

        lat = geo_data["results"][0]["geometry"]["location"]["lat"]
        lng = geo_data["results"][0]["geometry"]["location"]["lng"]

        # Search for hotels nearby
        places_url = "https://maps.googleapis.com/maps/api/place/nearbysearch/json"
        params = {
            "location": f"{lat},{lng}",
            "radius": 10000,  # 10km
            "type": "lodging",
            "key": api_key,
        }

        resp = requests.get(places_url, params=params)
        data = resp.json()

        hotels = []
        for place in data.get("results", [])[:5]:
            hotel = {
                "name": place.get("name"),
                "address": place.get("vicinity"),
                "rating": place.get("rating"),
                "total_ratings": place.get("user_ratings_total"),
                "price_level": place.get("price_level"),
                "place_id": place.get("place_id"),
            }
            hotels.append(hotel)

        return {
            "source": "google_places",
            "hotels": hotels,
            "dates": {"checkin": checkin, "checkout": checkout},
            "note": "Prices not available via Places API — check booking sites for rates.",
        }

    except Exception as e:
        logger.error(f"Google Places hotel search error: {e}")
        return {"error": str(e)}


def _google_places_restaurant_search(location, cuisine, price_level, api_key):
    """Search restaurants via Google Places API."""
    try:
        query = f"{cuisine + ' ' if cuisine else ''}restaurants in {location}"
        places_url = "https://maps.googleapis.com/maps/api/place/textsearch/json"
        params = {"query": query, "type": "restaurant", "key": api_key}

        resp = requests.get(places_url, params=params)
        data = resp.json()

        restaurants = []
        for place in data.get("results", [])[:5]:
            restaurant = {
                "name": place.get("name"),
                "address": place.get("formatted_address"),
                "rating": place.get("rating"),
                "total_ratings": place.get("user_ratings_total"),
                "price_level": place.get("price_level"),
                "open_now": place.get("opening_hours", {}).get("open_now"),
            }
            restaurants.append(restaurant)

        return {"source": "google_places", "restaurants": restaurants}

    except Exception as e:
        logger.error(f"Google Places restaurant search error: {e}")
        return {"error": str(e)}
