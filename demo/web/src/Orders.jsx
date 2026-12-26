import { day, money, plural } from "./format.js";

const LABELS = { paid: "Preparing", shipped: "On its way", cancelled: "Cancelled" };

export default function Orders({ data }) {
  const { orders, best } = data;
  const pending = orders.filter((order) => order.status === "paid").length;
  const largest = orders.reduce((max, order) => (order.total > max ? order.total : max), 0);
  return (
    <>
      <h1>{plural(orders.length, "order")}</h1>
      <p className="summary">
        Revenue <b>{money(data.revenue)}</b> · Average <b>{money(data.average)}</b> · Largest <b>{money(largest)}</b>
      </p>
      <p>{pending} to prepare</p>
      <p>{plural(data.customers, "customer")}</p>
      <p>
        Best seller: <b>{best.name}</b> <span>({best.sold} sold)</span>
      </p>
      <table>
        <tbody>
          {orders.map((order) => (
            <tr key={order.id}>
              <td>#{order.id}</td>
              <td>{order.customer}</td>
              <td>{day(order.placed)}</td>
              <td>{LABELS[order.status]}</td>
              <td className="number">{money(order.total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
