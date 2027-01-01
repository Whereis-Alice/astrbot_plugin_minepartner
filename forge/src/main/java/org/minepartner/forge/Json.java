package org.minepartner.forge;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonPrimitive;

/** Keep the connector envelope independent from the game so it can be tested offline. */
final class Json {
    static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();

    static JsonObject obj(Object... pairs) {
        JsonObject o = new JsonObject();
        for (int i = 0; i < pairs.length; i += 2) {
            Object value = pairs[i + 1];
            if (value != null) o.add((String) pairs[i], value instanceof JsonElement e ? e : GSON.toJsonTree(value));
        }
        return o;
    }

    static String str(JsonObject o, String key) {
        return o.get(key) instanceof JsonPrimitive val && val.isString() ? val.getAsString() : "";
    }

    static boolean yes(JsonObject o, String key) {
        return o.get(key) instanceof JsonPrimitive val && val.isBoolean() && val.getAsBoolean();
    }

    static int num(JsonObject o, String key, int fallback) {
        if (!o.has(key)) return fallback;
        require(o.get(key) instanceof JsonPrimitive p && p.isNumber(), "参数无效");
        try { return o.get(key).getAsBigDecimal().intValueExact(); }
        catch (ArithmeticException e) { throw fail("参数无效"); }
    }

    static JsonArray array(JsonObject o, String key) {
        require(o.get(key) instanceof JsonArray, "参数无效");
        return o.getAsJsonArray(key);
    }

    static final class Refused extends RuntimeException {
        Refused(String reason) { super(reason); }
    }

    static Refused fail(String reason) { return new Refused(reason); }

    static void require(boolean condition, String reason) {
        if (!condition) throw fail(reason);
    }

    private Json() {}
}
