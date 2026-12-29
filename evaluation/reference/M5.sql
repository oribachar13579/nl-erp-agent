WITH yearly AS (
    SELECT
        c.CustomerID,
        c.CompanyName,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2019'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2019,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2020'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2020,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2021'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2021,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2022'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2022
    FROM Customers AS c
    JOIN Orders AS o ON o.CustomerID = c.CustomerID
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    GROUP BY c.CustomerID, c.CompanyName
)
SELECT
    CustomerID  AS customer_id,
    CompanyName AS company_name,
    ROUND(revenue_2019, 2) AS revenue_2019,
    ROUND(revenue_2020, 2) AS revenue_2020,
    ROUND(revenue_2021, 2) AS revenue_2021,
    ROUND(revenue_2022, 2) AS revenue_2022
FROM yearly
WHERE yearly.revenue_2020 < yearly.revenue_2019
  AND yearly.revenue_2021 < yearly.revenue_2020
  AND yearly.revenue_2022 < yearly.revenue_2021
ORDER BY customer_id;