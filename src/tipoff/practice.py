"""A pretend shop with one lamp. Change its price and watch an alert arrive.

It's a normal product page, so Tipoff reads it exactly as it reads a real shop.
"""

import json
from html import escape
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from tipoff.models import format_money

NAME = "Brass desk lamp"
PICTURE = "/static/lamp.svg"
LAMP = "/practice/lamp"


class Lamp(BaseModel):
    price: float = Field(gt=0, le=10**8)
    available: bool
    condition: Literal["new", "used"]
    description: str = Field(max_length=500)


def practice_shop() -> APIRouter:
    router = APIRouter(prefix="/practice")
    shelf = {
        "lamp": Lamp(
            price=2499, available=True, condition="new", description="Solid brass, with an E27 bulb."
        )
    }

    @router.get("/lamp")
    def show() -> HTMLResponse:
        return HTMLResponse(_page(shelf["lamp"]))

    @router.put("/lamp")
    def change(lamp: Lamp) -> Lamp:
        shelf["lamp"] = lamp
        return lamp

    return router


def _page(lamp: Lamp) -> str:
    data = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": NAME,
        "image": PICTURE,
        "description": lamp.description,
        "offers": {
            "@type": "Offer",
            "price": lamp.price,
            "priceCurrency": "INR",
            "availability": "https://schema.org/" + ("InStock" if lamp.available else "OutOfStock"),
            "itemCondition": "https://schema.org/"
            + ("NewCondition" if lamp.condition == "new" else "UsedCondition"),
        },
    }
    # Inside a script block, "<" could end the block early. Written this way, it can't.
    product = json.dumps(data).replace("<", "\\u003c")

    def chosen(yes: bool) -> str:
        return " selected" if yes else ""

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{NAME} | Practice shop</title>
<link rel="stylesheet" href="/static/practice.css">
<script type="application/ld+json">{product}</script>
<script src="/static/practice.js" defer></script>
</head>
<body>
<main>
  <p class="shop">Practice shop</p>
  <img src="{PICTURE}" alt="" width="240" height="240">
  <h1>{NAME}</h1>
  <p class="price">{escape(format_money(round(lamp.price * 100), "INR"))}</p>
  <p>{escape(lamp.description)}</p>
  <p>{"In stock" if lamp.available else "Out of stock"}, {lamp.condition}</p>
</main>
<form id="change">
  <h2>You run this shop</h2>
  <p>Watch this page in Tipoff, lower the price here, then press “Check now” there.</p>
  <label>Price in rupees
    <input name="price" type="number" min="1" step="any" required value="{lamp.price:.10g}"></label>
  <label>Description
    <textarea name="description" rows="3" maxlength="500">{escape(lamp.description)}</textarea></label>
  <label>Stock <select name="available">
    <option value="yes"{chosen(lamp.available)}>In stock</option>
    <option value="no"{chosen(not lamp.available)}>Out of stock</option>
  </select></label>
  <label>Condition <select name="condition">
    <option value="new"{chosen(lamp.condition == "new")}>New</option>
    <option value="used"{chosen(lamp.condition == "used")}>Used</option>
  </select></label>
  <button>Change the page</button>
  <p id="result" role="status"></p>
</form>
</body>
</html>"""
