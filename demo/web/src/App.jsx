import { useEffect, useState } from "react";
import Cart from "./Cart.jsx";
import Catalog from "./Catalog.jsx";
import Orders from "./Orders.jsx";

const SCREENS = { catalog: Catalog, cart: Cart, orders: Orders };
const URLS = { catalog: "/api/products", cart: "/api/cart", orders: "/api/orders" };

export default function App() {
  const screen = new URLSearchParams(location.search).get("screen") ?? "catalog";
  const [data, setData] = useState(null);
  useEffect(() => {
    fetch(URLS[screen])
      .then((response) => response.json())
      .then((body) => setData(body));
  }, [screen]);
  const Screen = SCREENS[screen];
  return (
    <main>
      <nav>
        <strong>Corner Shop</strong>
        {Object.keys(SCREENS).map((name) => (
          <a key={name} href={`?screen=${name}`} aria-current={name === screen ? "page" : undefined}>
            {name}
          </a>
        ))}
      </nav>
      {data ? <Screen data={data} /> : <p>Loading…</p>}
    </main>
  );
}
