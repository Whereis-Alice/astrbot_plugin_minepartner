package org.minepartner.forge;

import com.google.gson.JsonObject;
import java.io.ByteArrayInputStream;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.Arrays;
import java.util.Base64;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLEngine;
import javax.net.ssl.TrustManagerFactory;

import static org.minepartner.forge.Json.*;

/** The private server identity and exactly one trusted PC. No AstrBot secret on the game host. */
final class Pairing {
    static final String PROTOCOL = "minepartner/1";
    private final SSLContext context;
    private final X509Certificate pc;
    private final X509Certificate server;
    final String name;

    private Pairing(SSLContext context, X509Certificate pc, X509Certificate server, String name) {
        this.context = context;
        this.pc = pc;
        this.server = server;
        this.name = name;
    }

    @Override public boolean equals(Object other) {
        return other instanceof Pairing p && name.equals(p.name) && pc.equals(p.pc) && server.equals(p.server);
    }

    @Override public int hashCode() { return name.hashCode(); }

    boolean sameController(Pairing other) { return pc.equals(other.pc); }

    static Pairing load(JsonObject input) {
        char[] password = str(input, "password").toCharArray();
        try {
            require(password.length >= 24 && password.length <= 128, "电脑中转配置不完整");
            var server = KeyStore.getInstance("PKCS12");
            server.load(decode(input, "identity"), password);
            require(server.size() == 1 && server.isKeyEntry("server"), "请使用服务端配置");
            var cert = (X509Certificate)server.getCertificate("server");
            cert.checkValidity();
            String name = str(input, "name");
            require(name.matches("[a-f0-9]{32}\\.minepartner\\.invalid") &&
                    cert.getSubjectAlternativeNames().stream().anyMatch(x -> x.get(0).equals(2)
                            && name.equals(x.get(1))), "服务端证书不匹配");
            var pc = (X509Certificate)CertificateFactory.getInstance("X.509").generateCertificate(decode(input, "pc"));
            pc.checkValidity();
            require(!cert.equals(pc) && pc.getBasicConstraints() < 0, "电脑证书无效");
            var trust = KeyStore.getInstance("PKCS12");
            trust.load(null, null);
            trust.setCertificateEntry("pc", pc);
            var keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
            keys.init(server, password);
            var trusted = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            trusted.init(trust);
            var context = SSLContext.getInstance("TLSv1.3");
            context.init(keys.getKeyManagers(), trusted.getTrustManagers(), null);
            return new Pairing(context, pc, cert, name);
        } catch (Exception e) {
            throw fail("请重新生成电脑与服务端配对文件");
        } finally {
            Arrays.fill(password, '\0');
        }
    }

    private static ByteArrayInputStream decode(JsonObject o, String key) {
        String value = str(o, key);
        require(!value.isBlank() && value.length() < 12288, "证书长度无效");
        return new ByteArrayInputStream(Base64.getDecoder().decode(value));
    }

    SSLEngine engine() {
        var ssl = context.createSSLEngine();
        ssl.setUseClientMode(false);
        var p = ssl.getSSLParameters();
        p.setProtocols(new String[]{"TLSv1.3"});
        p.setApplicationProtocols(new String[]{PROTOCOL});
        p.setNeedClientAuth(true);
        ssl.setSSLParameters(p);
        return ssl;
    }

    boolean paired(SSLEngine ssl) {
        try {
            pc.checkValidity();
            server.checkValidity();
            return PROTOCOL.equals(ssl.getApplicationProtocol()) &&
                    pc.equals(ssl.getSession().getPeerCertificates()[0]);
        } catch (Exception ignored) {
            return false;
        }
    }
}
