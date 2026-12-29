SELECT
    OrderID            AS order_id,
    ShipCountry        AS ship_country,
    date(RequiredDate) AS required_date,
    date(ShippedDate)  AS shipped_date
FROM Orders
WHERE ShippedDate IS NULL OR date(ShippedDate) > '2023-10-28'
ORDER BY required_date;