export const money = (value) => `$${value.toFixed(2)}`;

export const stars = (rating) => (rating === null ? "No reviews" : `${rating.toFixed(1)} / 5`);

export const day = (iso) => {
  const [year, month, date] = iso.split("-");
  return `${date}/${month}/${year}`;
};

export const plural = (count, word) => `${count} ${count === 1 ? word : word + "s"}`;
