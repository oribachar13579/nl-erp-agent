SELECT
    ShipCountry AS ship_country,
    COUNT(*)    AS order_count
FROM Orders
WHERE (ShippedDate IS NULL OR date(ShippedDate) > '2023-10-28')
  AND date(RequiredDate) < '2023-10-28'
GROUP BY ShipCountry
ORDER BY order_count DESC, ship_country;