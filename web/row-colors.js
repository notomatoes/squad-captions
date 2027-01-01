const rowPalette = ['#ffe45c', '#ff9d52', '#74c5ff', '#80e694'];

// Row numbers are stable across drags. Rank all four by height, including empty rows.
function colorsByRow(rowY) {
  const order = [1, 2, 3, 4];
  if (rowY) order.sort((a, b) => rowY[a - 1] - rowY[b - 1]);
  const colors = ['#dce3ec']; // Unassigned speaker.
  order.forEach((row, rank) => { colors[row] = rowPalette[rank]; });
  return colors;
}
