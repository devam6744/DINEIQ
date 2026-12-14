# DineIQ Domain Glossary

DineIQ is a QR-based digital dining and ordering system for a single restaurant, covering table dine-in, counter takeaway, kitchen preparation, waiter service, billing, and loyalty rewards.

## Language

**Customer**:
A phone-verified guest identified by a 10-digit mobile number and name. Not a staff login account.
_Avoid_: Guest, user, client

**StaffUser**:
An authenticated restaurant employee assigned one role: `admin`, `waiter`, or `kitchen`.
_Avoid_: Employee, operator, agent

**Table**:
A physical dine-in seating unit identified by a unique table number and static QR code.
_Avoid_: Seat, booth, station

**TableSession**:
A single dining or takeaway visit owned by one **Customer**. A dine-in **TableSession** is tied to a **Table** and carries a 4-digit **Join Code**; a takeaway **TableSession** has no **Table**.
_Avoid_: Visit, tab, check

**Owner**:
The **Customer** who initiated a **TableSession**. Only the **Owner** can request the **Bill**, redeem loyalty points, or pay on a phone.
_Avoid_: Host, primary guest

**Member**:
A **Customer** who joined an active dine-in **TableSession** using its 4-digit **Join Code**. Can order, cancel their own waiting **Order**, complain, and rate their own items.
_Avoid_: Co-diner, participant-owner

**Join Code**:
A 4-digit code assigned to an open dine-in **TableSession**, used both to verify table presence with a waiter and to admit a **Member** to the table.
_Avoid_: PIN, OTP, table password

**Table Verification**:
The physical confirmation by a waiter that a **Customer** at an unverified dine-in **TableSession** matches the **Join Code** on their phone before any **Order** reaches the kitchen.
_Avoid_: Auto-approval, check-in

**Order**:
A single submission of one or more **OrderItems** within a **TableSession**, tagged by an integer token number and an `order_type` (`dine_in` or `takeaway`).
_Avoid_: Ticket, basket, cart

**Parcel Order**:
An **Order** placed inside a dine-in **TableSession** with `order_type` set to `takeaway` so it is packed to go while remaining on the same dine-in **Bill**.
_Avoid_: Counter takeaway, standalone takeaway

**Takeaway Session**:
A **TableSession** without a **Table**, whose **Orders** require kitchen acceptance followed by prepayment before preparation starts.
_Avoid_: Parcel order

**Bill**:
The single GST-calculated invoice (`DIQ-xxxxxx`) generated for a **TableSession** once billing is requested, tracking subtotal, discount, CGST, SGST, loyalty points, and payment settlement.
_Avoid_: Receipt, order total

**Service Request**:
A "Call Waiter" request raised under the special `Call Waiter` category within a **TableSession**, excluded from **Complaint** analytics.
_Avoid_: Complaint, ticket

**Complaint**:
An issue raised by a **TableSession** participant under a non-service-request category (such as Food Quality, Service, Billing, Cleanliness, or Other) requiring waiter acknowledgement and documented resolution.
_Avoid_: Service request, feedback
