SELECT
    c.CustomerID           AS customer_id,
    c.CompanyName          AS company_name,
    COUNT(o.OrderID)       AS order_count,
    date(MAX(o.OrderDate)) AS last_order_date
FROM Customers AS c
LEFT JOIN Orders AS o ON o.CustomerID = c.CustomerID
GROUP BY c.CustomerID, c.CompanyName
ORDER BY c.CustomerID;