SELECT
    c.CustomerID     AS customer_id,
    COUNT(o.OrderID) AS order_count
FROM Customers AS c
LEFT JOIN Orders AS o ON o.CustomerID = c.CustomerID
WHERE c.CompanyName = 'IT'
GROUP BY c.CustomerID
ORDER BY c.CustomerID;