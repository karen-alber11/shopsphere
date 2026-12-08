"use strict";

const CART_KEY = "shopsphere_cart_v1";
let checkoutInProgress = false;

function readCart() {
    try {
        const value = JSON.parse(localStorage.getItem(CART_KEY) || "[]");
        return Array.isArray(value) ? value : [];
    } catch {
        return [];
    }
}

function saveCart(cart) {
    localStorage.setItem(CART_KEY, JSON.stringify(cart));
    renderCart();
}

function money(amount) {
    return new Intl.NumberFormat("en-EG", {
        style: "currency",
        currency: "EGP",
        minimumFractionDigits: 2
    }).format(amount);
}

function addProduct(button) {
    const product = {
        id: Number(button.dataset.id),
        name: button.dataset.name,
        price: Number(button.dataset.price),
        image: button.dataset.image || "",
        quantity: 1
    };

    if (!Number.isInteger(product.id) ||
        !Number.isFinite(product.price) ||
        product.price <= 0) {
        return;
    }

    const cart = readCart();
    const existing = cart.find(item => item.id === product.id);

    if (existing) {
        existing.quantity += 1;
    } else {
        cart.push(product);
    }

    saveCart(cart);

    const originalText = button.textContent;
    button.textContent = "Added";
    window.setTimeout(() => {
        button.textContent = originalText;
    }, 900);
}

function changeQuantity(productId, amount) {
    const cart = readCart();
    const item = cart.find(entry => entry.id === productId);

    if (!item) return;

    item.quantity += amount;

    saveCart(cart.filter(entry => entry.quantity > 0));
}

function removeProduct(productId) {
    saveCart(readCart().filter(item => item.id !== productId));
}

function makeCartItem(item) {
    const wrapper = document.createElement("div");
    wrapper.className = "cart-item";

    const heading = document.createElement("div");
    heading.className = "cart-item-heading";

    const name = document.createElement("span");
    name.textContent = item.name;

    const lineTotal = document.createElement("span");
    lineTotal.textContent = money(item.price * item.quantity);

    heading.append(name, lineTotal);

    const controls = document.createElement("div");
    controls.className = "cart-item-controls";

    const decrease = document.createElement("button");
    decrease.type = "button";
    decrease.textContent = "−";
    decrease.setAttribute("aria-label", `Decrease ${item.name} quantity`);
    decrease.addEventListener("click", () => changeQuantity(item.id, -1));

    const quantity = document.createElement("span");
    quantity.textContent = String(item.quantity);

    const increase = document.createElement("button");
    increase.type = "button";
    increase.textContent = "+";
    increase.setAttribute("aria-label", `Increase ${item.name} quantity`);
    increase.addEventListener("click", () => changeQuantity(item.id, 1));

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "remove-item";
    remove.textContent = "Remove";
    remove.addEventListener("click", () => removeProduct(item.id));

    controls.append(decrease, quantity, increase, remove);
    wrapper.append(heading, controls);

    return wrapper;
}

function renderCart() {
    const container = document.getElementById("cart-items");
    if (!container) return;

    const cart = readCart();
    const count = cart.reduce((sum, item) => sum + item.quantity, 0);
    const subtotal = cart.reduce(
        (sum, item) => sum + item.price * item.quantity,
        0
    );

    container.replaceChildren();

    for (const item of cart) {
        container.appendChild(makeCartItem(item));
    }

    document.getElementById("cart-count").textContent = String(count);
    document.getElementById("cart-subtotal").textContent = money(subtotal);
    document.getElementById("cart-empty").hidden = cart.length > 0;

    const checkoutButton = document.getElementById("checkout-button");

    if (checkoutButton) {
        checkoutButton.disabled = cart.length === 0 || checkoutInProgress;
        checkoutButton.textContent = checkoutInProgress
            ? "Placing order..."
            : "Checkout";
    }
}


function showCheckoutMessage(message, isError = false) {
    const element = document.getElementById("checkout-message");
    if (!element) return;

    element.textContent = message;
    element.classList.toggle("checkout-error", isError);
}


async function checkoutCart() {
    if (checkoutInProgress) return;

    const cart = readCart();

    if (cart.length === 0) {
        showCheckoutMessage("Your cart is empty.", true);
        return;
    }

    const items = cart.map(item => ({
        product_id: Number(item.id),
        quantity: Number(item.quantity)
    }));

    checkoutInProgress = true;
    renderCart();
    showCheckoutMessage("Validating products and stock...");

    try {
        const response = await fetch("/api/checkout", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "Accept": "application/json"
            },
            body: JSON.stringify({ items })
        });

        const result = await response.json().catch(() => ({}));

        if (!response.ok) {
            const detail = result.detail;
            const message = typeof detail === "string"
                ? detail
                : detail?.message || "Checkout failed. Please try again.";

            throw new Error(message);
        }

        // Clear the cart only after the server confirms success.
        saveCart([]);

        showCheckoutMessage(
            `Order #${result.order_id} placed successfully. ` +
            `Total: ${money(Number(result.total_egp))}.`
        );

    } catch (error) {
        showCheckoutMessage(error.message, true);

    } finally {
        checkoutInProgress = false;
        renderCart();
    }
}


document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".add-to-cart").forEach(button => {
        button.addEventListener("click", () => addProduct(button));
    });

    document.getElementById("clear-cart")?.addEventListener("click", () => {
        saveCart([]);
        showCheckoutMessage("");
    });

    document.getElementById("checkout-button")?.addEventListener(
        "click",
        checkoutCart
    );

    renderCart();
});
