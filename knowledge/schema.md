## Tables <!-- always -->
Database: NlpSql (ClickHouse). Reference tables as NlpSql.<Table>. Names are case-sensitive.
- NlpSql.SalesData: the fact table. One row per order (OrderID is unique).
- NlpSql.Customers(CustomerID, CustomerName, Region): customer master data.
- NlpSql.Products(ProductID, ProductName, Category, ListPrice, UnitCost): product catalogue.
- NlpSql.Segments(SegmentID, SegmentName, DiscountPct): sales channels and their discount.
- NlpSql.Teams(TeamID, TeamName)
- NlpSql.SalesExecutives(SalesExecutiveID, SalesExecutiveName, Team)
No other tables exist or may be queried.

## SalesData columns <!-- always -->
OrderID (like ORD00001), OrderDate (Date), CustomerName, Product, Category, Quantity (units sold),
SalesAmount (revenue of the order = Quantity x UnitPrice), UnitPrice (selling price per unit after segment discount),
CostPrice (cost PER UNIT), TotalCost (= Quantity x CostPrice), Profit (= SalesAmount - TotalCost),
Region (the customer's region), Segment (Retail, Online, Corporate, Wholesale),
Team (the sales executive's team), SalesExecutive (name).
Region, Team and Category always agree with the lookup tables, so no join is needed for them.

## Definitions <!-- always -->
Revenue = sum(SalesAmount). Profit = sum(Profit). Profit margin = sum(Profit) / sum(SalesAmount).
CostPrice is per unit; the total cost of an order is TotalCost. Do not add currency symbols: the currency is not specified.
Data covers 2025-01-01 to 2026-12-31. Orders dated after today are placeholders until their date arrives.
Do not filter on today() or now() unless the user asks for "so far" or "to date"; "this year" means calendar year 2026.

## Dialect notes <!-- always -->
ClickHouse SQL. Useful functions: toYear(OrderDate), toQuarter(OrderDate), toMonth(OrderDate), toStartOfMonth(OrderDate),
toStartOfQuarter(OrderDate), uniqExact(x), sumIf(x, condition), round(x, 2).
Always give computed columns a readable alias (AS revenue). Always use GROUP BY / ORDER BY for rankings.
For "top N" use ORDER BY ... DESC LIMIT N. Never use SELECT *.
