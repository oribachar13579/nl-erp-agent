SELECT
    s.CompanyName AS shipper,
    COUNT(*)      AS order_count
FROM Orders AS o
JOIN Shippers AS s ON o.ShipVia = s.ShipperID
WHERE date(o.ShippedDate) <= '2023-10-28'
GROUP BY s.ShipperID, s.CompanyName
ORDER BY order_count DESC;