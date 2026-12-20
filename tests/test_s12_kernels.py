"""Sprint 12: composición de kernels, condición de Mercer y condiciones KKT."""
import pickle

import numpy as np
import pytest
from sklearn.base import clone

from app.ml import kkt, mercer
from app.ml.compose import CATALOG, CompositeKernel, SpecError, diag, formula, gram, tunables, validate_tree, with_values
from app.ml.estimators import KSVC, KSVR
from app.ml.kernels import canonical_name, make_kernel

RNG = np.random.default_rng(7)
X = RNG.uniform(0, 1, (40, 3))
Y = RNG.uniform(0, 1, (15, 3))


def leaf(name="rbf", **kw):
    return {"op": "kernel", "kernel": name, **kw}


def G(tree, A=X, B=X, features=None):
    return gram(validate_tree(tree, features), A, B)


def test_cada_operacion_coincide_con_su_calculo_escalar():
    a, b = leaf("rbf", gamma=2.0), leaf("linear")
    Ka = np.array([[np.exp(-2.0 * np.sum((x - y) ** 2)) for y in Y] for x in X])
    Kb = np.array([[float(np.dot(x, y)) for y in Y] for x in X])
    casos = [({"op": "sum", "children": [a, b], "weights": [0.3, 2]}, 0.3 * Ka + 2 * Kb),
             ({"op": "product", "children": [a, b]}, Ka * Kb), ({"op": "scale", "a": 3, "child": a}, 3 * Ka),
             ({"op": "shift", "c": 0.5, "child": b}, Kb + 0.5), ({"op": "power", "d": 3, "child": b}, Kb ** 3),
             ({"op": "exp", "child": b}, np.exp(Kb)),
             ({"op": "normalize", "child": b}, Kb / np.outer(np.linalg.norm(X, axis=1), np.linalg.norm(Y, axis=1)))]
    for tree, ref in casos:
        np.testing.assert_allclose(G(tree, X, Y), ref, rtol=1e-12, err_msg=tree["op"])


def test_por_grupos_de_variables():
    tree = {"op": "sum", "children": [leaf("rbf", gamma=1, features=["c"]), leaf("linear", features=["a", "b"])]}
    ref = np.exp(-(X[:, [2]] - Y[:, 2]) ** 2) + X[:, :2] @ Y[:, :2].T
    np.testing.assert_allclose(G(tree, X, Y, ["a", "b", "c"]), ref, rtol=1e-12)
    with pytest.raises(SpecError, match="no están en los datos"):
        validate_tree(tree, ["a", "b"])
    with pytest.raises(SpecError, match="no se han asociado"):
        gram(validate_tree(tree), X, Y)


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_la_diagonal_coincide_con_la_matriz(name):
    tree = validate_tree(leaf(name, gamma=0.7, degree=2, coef0=0.4))
    np.testing.assert_allclose(diag(tree, X), np.diag(gram(tree, X, X)), atol=1e-12)


@pytest.mark.parametrize("bad, msg", [
    ({"op": "__import__('os')"}, "no permitida"), ({"op": "kernel", "kernel": "eval"}, "desconocido"), ("rbf", "objeto"),
    ({"op": "sum", "children": [leaf()]}, "al menos dos"), ({"op": "sum", "children": [leaf()] * 5}, "hasta 4"),
    ({"op": "sum", "children": [leaf(), leaf()], "weights": [1]}, "un peso"), (leaf(gamma=float("nan")), "número"),
    (leaf(gamma="1"), "número"), (leaf(gamma=-1), "entre"), ({"op": "power", "d": 1.5, "child": leaf()}, "entero"),
    ({"op": "exp", "child": {"op": "exp", "child": {"op": "exp", "child": {"op": "exp", "child": leaf()}}}}, "niveles"),
])
def test_un_arbol_mal_formado_se_rechaza(bad, msg):
    with pytest.raises(SpecError, match=msg):
        validate_tree(bad)


def check(tree, A=X, nonneg=True):
    t = validate_tree(tree)
    return mercer.check(t, gram(t, A, A), A.shape[1], nonneg)


@pytest.mark.parametrize("name", [n for n in CATALOG if n not in ("sigmoid", "hyperbolic", "triangle", "chisq")])
def test_los_validos_por_construccion_no_tienen_valores_propios_negativos(name):
    for g in (0.05, 0.5, 1.0):
        r = check(leaf(name, gamma=g, degree=2, coef0=0.5))
        assert r["regla"] == "sdp" and r["numerico"]["sdp"], (name, g, r["numerico"]["min"])


def test_casos_no_validos_se_detectan():
    Z = np.random.default_rng(0).uniform(0, 1, (300, 7))
    assert check(leaf("triangle", gamma=1.0), Z)["veredicto"]["clave"] == "no_sdp"
    assert check(leaf("canberra", gamma=10.0), Z)["numerico"]["sdp"] is False
    assert check(leaf("hyperbolic", gamma=1.0, coef0=-1.0), Z)["veredicto"]["clave"] == "no_sdp"
    assert check(leaf("mrbf", gamma=1.0, degree=3))["regla"] == "sin"
    assert check(leaf("wendland", gamma=1.0), Z)["veredicto"]["clave"] == "construccion"
    assert check(leaf("triangle", gamma=0.4), X[:, :1])["veredicto"]["clave"] == "construccion"
    r = check(leaf("chisq"))
    assert r["veredicto"]["clave"] == "condicional" and not r["numerico"]["sdp"] and r["numerico"]["cond"]
    assert check({"op": "exp", "child": leaf("chisq")})["regla"] == "sdp"            # Schoenberg
    assert check({"op": "scale", "a": -1, "child": leaf()})["veredicto"]["clave"] == "no_sdp"
    assert "identidad" in " ".join(check(leaf("rquadratic", coef0=0))["razones"])


def test_kkt_svr_resuelto_a_mano():
    """Dos puntos, kernel lineal, x = 0 y 1, y = 0 y 1, ε = 0,1: la recta más plana que cabe en el tubo tiene w = 0,8."""
    A, y = np.array([[0.0], [1.0]]), np.array([0.0, 1.0])
    r = kkt.solve(A @ A.T, y, "regresion", C=10, eps=0.1, tol=1e-8)
    np.testing.assert_allclose(r["beta"], [-0.8, 0.8], atol=1e-6)
    assert r["b"] == pytest.approx(0.1, abs=1e-6)
    assert r["resumen"]["primal"] == pytest.approx(0.32, abs=1e-6) and r["resumen"]["dual"] == pytest.approx(0.32, abs=1e-6)
    assert r["resumen"]["cumple"]


def test_kkt_svc_resuelto_a_mano():
    """Margen duro 1-D: x = −1 y 1 dan w = 1, b = 0 y α = 1/2 en ambos."""
    A, y = np.array([[-1.0], [1.0]]), np.array([-1.0, 1.0])
    r = kkt.solve(A @ A.T, y, "clasificacion", C=10, tol=1e-8)
    np.testing.assert_allclose(r["alpha"], [0.5, 0.5], atol=1e-6)
    assert r["resumen"]["cumple"] and r["resumen"]["primal"] == pytest.approx(0.5, abs=1e-6)


@pytest.mark.parametrize("data", list(kkt.EXAMPLES))
@pytest.mark.parametrize("C", [0.1, 10.0, 1000.0])
def test_kkt_se_cumplen_en_problemas_convexos(data, C):
    A, y, _ = kkt.example(data)
    tree = validate_tree({"op": "sum", "children": [leaf("rbf", gamma=10), leaf("linear")], "weights": [1, 0.5]})
    s = kkt.solve(gram(tree, A, A), y, kkt.EXAMPLES[data][0], C, 0.1)["resumen"]
    assert s["convergio"] and s["cumple"], [c for c in s["condiciones"] if not c["ok"]]
    assert s["primal"] >= s["dual"] - 1e-6 * abs(s["primal"])          # dualidad débil
    assert sum(g["n"] for g in s["grupos"]) == len(y)


def test_mas_c_menos_vectores_acotados():
    A, y, _ = kkt.example("seno")
    path = kkt.c_path(gram(validate_tree(leaf("rbf", gamma=10)), A, A), y, "regresion", 1.0, 0.1)
    assert path[0]["acotados"] > path[-1]["acotados"] and len(path) == 9


def test_estimadores_con_kernel_compuesto():
    tree = validate_tree({"op": "product", "children": [leaf("rbf", gamma=1), leaf("poly", gamma=1, coef0=1, degree=2)]})
    y = np.sin(3 * X[:, 0]) + X[:, 1]
    est = KSVR(kernel="composite", C=10, epsilon=0.01, kernel_spec=tree)
    assert clone(est).get_params()["kernel_spec"] == tree
    est.fit(X, y)
    np.testing.assert_allclose(pickle.loads(pickle.dumps(est)).predict(Y), est.predict(Y))
    assert est.score(X, y) > 0.95
    c = KSVC(kernel="composite", C=10, kernel_spec=tree).fit(X, (y > np.median(y)).astype(int))
    assert c.predict(Y).shape == (15,)
    # una hoja sola equivale al kernel de siempre
    a = KSVR(kernel="composite", C=5, kernel_spec=validate_tree(leaf("laplacian", gamma=0.5))).fit(X, y).predict(Y)
    np.testing.assert_allclose(a, KSVR(kernel="laplacian", gamma=0.5, C=5).fit(X, y).predict(Y))
    with pytest.raises(ValueError, match="Falta la definición"):
        KSVR(kernel="composite").fit(X, y)
    with pytest.raises(ValueError, match="no es un kernel"):
        make_kernel("mlp", 1.0)
    assert canonical_name("composite") == "composite" and isinstance(CompositeKernel(tree).tree, dict)


def test_formula_y_parametros_ajustables():
    t = validate_tree({"op": "sum", "weights": [0.5, 1], "children": [leaf("rbf", gamma=1.5),
                       {"op": "power", "d": 2, "child": leaf("linear", features=["x", "y"])}]})
    assert formula(t) == "0,5·rbf(γ=1,5) + (linear({x, y}))^2"
    assert [p["key"] for p in tunables(t)] == ["peso/0", "peso/1", "gamma/0"]
    new = with_values(t, {"peso/0": 0.1, "gamma/0": 9.0})
    assert new["weights"] == [0.1, 1.0] and new["children"][0]["gamma"] == 9.0 and t["weights"][0] == 0.5
