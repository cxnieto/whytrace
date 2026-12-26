import { money, plural } from "./format.js";

export default function Cart({ data }) {
  const { lines, totals } = data;
  const missing = 100 - (totals.subtotal - totals.discount);
  return (
    <>
      <h1>Your cart: {plural(totals.items, "item")}</h1>
      <table>
        <tbody>
          {lines.map((line) => (
            <tr key={line.id}>
              <td>{line.name}</td>
              <td className="number">{line.quantity}</td>
              <td className="number">{money(line.unit_price)}</td>
              <td className="number">{money(line.unit_price * line.quantity)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <dl>
        <dt>Subtotal</dt>
        <dd>{money(totals.subtotal)}</dd>
        <dt>Discount ({data.code})</dt>
        <dd>{money(-totals.discount)}</dd>
        <dt>Tax</dt>
        <dd>{money(totals.tax)}</dd>
        <dt>Shipping</dt>
        <dd>{totals.shipping === 0 ? "Free" : money(totals.shipping)}</dd>
        <dt>Total</dt>
        <dd className="total">{money(totals.total)}</dd>
      </dl>
      <p>{missing > 0 ? `Add ${money(missing)} more for free shipping` : "You have free shipping"}</p>
    </>
  );
}
