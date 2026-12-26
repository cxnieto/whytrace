import { money, plural, stars } from "./format.js";

function Card({ product }) {
  const onSale = product.saving > 0;
  return (
    <article>
      <h2>{product.name}</h2>
      <p className="price">{money(product.price)}</p>
      <p className="saving">{onSale ? `Save ${money(product.saving)}` : "Regular price"}</p>
      <p className="stock">{product.stock}</p>
      <p className="rating">
        {stars(product.rating)} · {plural(product.reviews, "review")}
      </p>
    </article>
  );
}

export default function Catalog({ data }) {
  return (
    <>
      <h1>{plural(data.count, "product")}</h1>
      <section className="grid">
        {data.products.map((product) => (
          <Card key={product.id} product={product} />
        ))}
      </section>
    </>
  );
}
