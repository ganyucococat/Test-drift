#include <QtTest>

#include "core/effects/Effect.h"
#include "engine/compositor/GpuCompositor.h"
#include "engine/compositor/effects/EffectProcessor.h"
#include "core/effects/Mask.h"
#include "engine/gpu/effects/GpuEffectExecutor.h"
#include "engine/packages/effects/EffectCatalog.h"
#include "engine/packages/transitions/TransitionCatalog.h"

#include <QJsonDocument>
#include <QJsonObject>
#include <QMap>
#include <QRegularExpression>
#include <QSet>
#include <QTemporaryDir>

namespace {

QStringList g_failures;
QtMessageHandler g_previous = nullptr;

void captureFailures(QtMsgType type, const QMessageLogContext &context, const QString &message)
{
    if (message.contains(QLatin1String("compile failed")) || message.contains(QLatin1String("link failed"))
        || message.contains(QLatin1String("FBO alloc failed")) || message.contains(QLatin1String("failed to load")))
        g_failures.append(message);
    if (g_previous)
        g_previous(type, context, message);
}

QStringList rootsFromEnv(const char *name, const QStringList &fallback)
{
    const QString raw = qEnvironmentVariable(name);
    return raw.isEmpty() ? fallback : raw.split(QDir::listSeparator(), Qt::SkipEmptyParts);
}

QImage testFrame()
{
    QImage frame(160, 90, QImage::Format_RGBA8888);
    for (int y = 0; y < frame.height(); ++y)
        for (int x = 0; x < frame.width(); ++x)
            frame.setPixelColor(x, y, QColor::fromHsv((x * 360) / frame.width(), 160, 60 + y * 2));
    return frame;
}

// Reads the manifest of every package directly under the roots, without the catalog loader, so a
// package the loader drops is still expected. First root wins on a duplicate id, as in the loader.
QMap<QString, QString> gpuManifestsOnDisk(const QStringList &roots, const QString &manifestName,
                                          bool requireGpuBackend)
{
    QMap<QString, QString> idToPackageDir;
    for (const QString &root : roots) {
        const QFileInfoList subdirs =
            QDir(root).entryInfoList(QDir::Dirs | QDir::NoDotAndDotDot, QDir::Name);
        for (const QFileInfo &info : subdirs) {
            QFile file(QDir(info.absoluteFilePath()).filePath(manifestName));
            if (!file.open(QIODevice::ReadOnly))
                continue;
            const QJsonObject object = QJsonDocument::fromJson(file.readAll()).object();
            const QString id = object.value(QLatin1String("id")).toString(info.fileName());
            if (requireGpuBackend && object.value(QLatin1String("backend")).toString() != QLatin1String("gpu"))
                continue;
            if (!idToPackageDir.contains(id))
                idToPackageDir.insert(id, info.absoluteFilePath());
        }
    }
    return idToPackageDir;
}

QMap<QString, QString> filtered(const QMap<QString, QString> &all, const QRegularExpression &filter)
{
    QMap<QString, QString> out;
    for (auto it = all.cbegin(); it != all.cend(); ++it)
        if (filter.match(it.key()).hasMatch())
            out.insert(it.key(), it.value());
    return out;
}

} // namespace

// Compiles and runs every GPU package under DRIFT_TEST_EFFECT_ROOTS / DRIFT_TEST_TRANSITION_ROOTS
// (path lists) once at its defaults, so a shader that fails to compile or link is caught without
// opening the editor. DRIFT_TEST_ID_FILTER narrows it to ids matching a regular expression; a filter
// that matches no manifest fails. The effect list comes from the effect.json files on disk, and the
// test fails for every expected id the catalog, the shader compile or the run drops.
class EffectShadersTest : public QObject
{
    Q_OBJECT
private slots:
    void initTestCase();
    void everyEffectCompilesAndRuns();
    void everyTransitionCompilesAndRuns();
    void paddingEffectDrawsPastTheClipFrame();
    void textEffectsAskForTheGlyphIndex();

private:
    QStringList m_effectRoots;
    QStringList m_transitionRoots;
    QRegularExpression m_filter;
    QMap<QString, QString> m_expectedEffects; // id -> package dir, from effect.json with backend "gpu"
    QMap<QString, QString> m_expectedTransitions; // id -> package dir, from transition.json
};

void EffectShadersTest::initTestCase()
{
    QStandardPaths::setTestModeEnabled(true);
    m_effectRoots = rootsFromEnv("DRIFT_TEST_EFFECT_ROOTS", {QString::fromUtf8(DRIFT_TEST_EFFECTS_DIR)});
    m_transitionRoots =
        rootsFromEnv("DRIFT_TEST_TRANSITION_ROOTS", {QString::fromUtf8(DRIFT_TEST_TRANSITIONS_DIR)});
    m_filter = QRegularExpression(qEnvironmentVariable("DRIFT_TEST_ID_FILTER", QStringLiteral(".*")));
    QVERIFY2(m_filter.isValid(), qPrintable(m_filter.errorString()));
    const QMap<QString, QString> effectsOnDisk =
        gpuManifestsOnDisk(m_effectRoots, QStringLiteral("effect.json"), true);
    const QMap<QString, QString> transitionsOnDisk =
        gpuManifestsOnDisk(m_transitionRoots, QStringLiteral("transition.json"), false);
    QVERIFY2(!effectsOnDisk.isEmpty() || !transitionsOnDisk.isEmpty(),
             qPrintable(QStringLiteral("no gpu package manifest under ")
                        + (m_effectRoots + m_transitionRoots).join(u',')));
    m_expectedEffects = filtered(effectsOnDisk, m_filter);
    m_expectedTransitions = filtered(transitionsOnDisk, m_filter);
    QVERIFY2(!m_expectedEffects.isEmpty() || !m_expectedTransitions.isEmpty(),
             "DRIFT_TEST_ID_FILTER matches no gpu effect or transition manifest");
    reloadEffectCatalog(m_effectRoots);
    reloadTransitionCatalog(m_transitionRoots);
    g_previous = qInstallMessageHandler(captureFailures);
}

void EffectShadersTest::everyEffectCompilesAndRuns()
{
    if (!GpuEffectExecutor::instance().isAvailable())
        QSKIP("OpenGL offscreen context unavailable");

    const QImage frame = testFrame();
    QSet<QString> executed;
    QStringList broken;
    for (auto it = m_expectedEffects.cbegin(); it != m_expectedEffects.cend(); ++it) {
        const QString &id = it.key();
        const EffectPresetEntry *def = effectDefForId(id);
        if (!def) {
            broken.append(id + QLatin1String(": not in the effect catalog (manifest failed to parse)"));
            continue;
        }
        if (!def->isGpu || !def->gpu.valid
            || QFileInfo(def->gpu.packageDir).canonicalFilePath() != QFileInfo(it.value()).canonicalFilePath()) {
            broken.append(id + QLatin1String(": catalog entry is not the valid gpu package ") + it.value());
            continue;
        }

        g_failures.clear();
        drift::Effect effect;
        effect.catalogId = id;
        for (const drift::TimeUs time : {drift::TimeUs(0), drift::TimeUs(1'500'000)}) {
            const QImage out = EffectProcessor::applyEffects(frame, {effect}, time);
            QVERIFY2(!out.isNull(), qPrintable(id));
            if (qEnvironmentVariableIsSet("DRIFT_TEST_REPORT_DIFF")) {
                qint64 sum = 0;
                const QImage a = frame.convertToFormat(QImage::Format_RGBA8888);
                const QImage b = out.convertToFormat(QImage::Format_RGBA8888);
                for (int y = 0; y < a.height(); ++y)
                    for (int x = 0; x < a.width(); ++x)
                        sum += qAbs(a.pixelColor(x, y).red() - b.pixelColor(x, y).red())
                               + qAbs(a.pixelColor(x, y).green() - b.pixelColor(x, y).green())
                               + qAbs(a.pixelColor(x, y).blue() - b.pixelColor(x, y).blue())
                               + qAbs(a.pixelColor(x, y).alpha() - b.pixelColor(x, y).alpha());
                qInfo("%s t=%lld mean abs diff %.2f", qPrintable(id), static_cast<long long>(time),
                      double(sum) / (a.width() * a.height() * 4.0));
            }
        }
        if (!g_failures.isEmpty())
            broken.append(id + QLatin1String(": ") + g_failures.first());
        else
            executed.insert(id);
    }
    qInfo("%lld of %lld expected gpu effect packages compiled and ran", static_cast<long long>(executed.size()),
          static_cast<long long>(m_expectedEffects.size()));
    QVERIFY2(broken.isEmpty(), qPrintable(broken.join(QLatin1Char('\n'))));
    QCOMPARE(executed, QSet<QString>(m_expectedEffects.keyBegin(), m_expectedEffects.keyEnd()));
}

void EffectShadersTest::everyTransitionCompilesAndRuns()
{
    if (!GpuEffectExecutor::instance().isAvailable())
        QSKIP("OpenGL offscreen context unavailable");

    const QImage from = testFrame();
    QImage to = from;
    to.invertPixels();
    QSet<QString> executed;
    QStringList broken;
    for (auto it = m_expectedTransitions.cbegin(); it != m_expectedTransitions.cend(); ++it) {
        const QString &id = it.key();
        const TransitionPresetEntry *def = transitionDefForId(id);
        if (!def) {
            broken.append(id + QLatin1String(": not in the transition catalog (manifest failed to parse)"));
            continue;
        }
        if (!def->gpu.valid
            || QFileInfo(def->gpu.packageDir).canonicalFilePath() != QFileInfo(it.value()).canonicalFilePath()) {
            broken.append(id + QLatin1String(": catalog entry is not the valid gpu package ") + it.value());
            continue;
        }

        g_failures.clear();
        drift::Transition transition;
        const QMap<QString, QVariant> params = resolvedTransitionParameters(transition, *def);
        for (const double progress : {0.25, 0.5, 0.9}) {
            bool ok = false;
            const QImage out = GpuEffectExecutor::instance().apply(id, def->gpu, {from, to}, params, 0,
                                                                   progress, &ok);
            QVERIFY2(ok && !out.isNull(), qPrintable(id));
        }
        if (!g_failures.isEmpty())
            broken.append(id + QLatin1String(": ") + g_failures.first());
        else
            executed.insert(id);
    }
    qInfo("%lld of %lld expected transition packages compiled and ran", static_cast<long long>(executed.size()),
          static_cast<long long>(m_expectedTransitions.size()));
    QVERIFY2(broken.isEmpty(), qPrintable(broken.join(QLatin1Char('\n'))));
    QCOMPARE(executed, QSet<QString>(m_expectedTransitions.keyBegin(), m_expectedTransitions.keyEnd()));
}

// A "padding" effect paints everything outside the clip's own frame red. The clip is a 32 px square in
// the middle of a 128 px canvas; with padding 0.5 the layer is drawn 64 px wide around the same centre.
void EffectShadersTest::paddingEffectDrawsPastTheClipFrame()
{
    if (!GpuCompositor::isAvailable())
        QSKIP("OpenGL offscreen context unavailable");

    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    QVERIFY(QDir(dir.path()).mkpath(QStringLiteral("pad_probe")));
    const QString package = dir.path() + QStringLiteral("/pad_probe/");
    QFile json(package + QStringLiteral("effect.json"));
    QVERIFY(json.open(QIODevice::WriteOnly));
    json.write(R"({"id":"pad_probe","displayName":"Pad probe","category":"color","backend":"gpu","padding":0.5,
        "nextFeatures":["layout:padding"],"parameters":[],
        "pipeline":{"intermediateBuffers":[],"passes":[{"passIndex":0,"fragmentShader":"main.frag",
        "inputs":[{"type":"source_texture"}],"output":{"type":"canvas"}}]}})");
    json.close();
    QFile shader(package + QStringLiteral("main.frag"));
    QVERIFY(shader.open(QIODevice::WriteOnly));
    shader.write(R"(#version 330 core
in vec2 v_texCoord; out vec4 fragColor;
uniform sampler2D u_currentTexture;
uniform vec4 u_contentRect;
void main() {
    bool inside = all(greaterThanEqual(v_texCoord, u_contentRect.xy)) && all(lessThanEqual(v_texCoord, u_contentRect.zw));
    fragColor = inside ? texture(u_currentTexture, v_texCoord) : vec4(1.0, 0.0, 0.0, 1.0);
})");
    shader.close();
    reloadEffectCatalog({dir.path()});
    const EffectPresetEntry *def = effectDefForId(QStringLiteral("pad_probe"));
    QVERIFY(def && def->isGpu && def->gpu.valid);
    QCOMPARE(def->gpu.padding, 0.5f);

    QImage white(32, 32, QImage::Format_RGBA8888);
    white.fill(Qt::white);
    GpuLayer layer;
    layer.source = white;
    layer.rect = QRectF(48, 48, 32, 32);
    layer.valid = true;
    drift::Effect effect;
    effect.catalogId = QStringLiteral("pad_probe");
    GpuScene scene;
    scene.canvasSize = QSize(128, 128);
    scene.backgroundColor = Qt::black;

    GpuItem padded;
    padded.layer = layer;
    padded.layer.effects = {effect};
    scene.items = {padded};
    const QImage out = GpuCompositor::render(scene).convertToFormat(QImage::Format_RGBA8888);
    QVERIFY(!out.isNull());
    QCOMPARE(out.pixelColor(64, 64), QColor(Qt::white));
    QCOMPARE(out.pixelColor(40, 64), QColor(Qt::red));
    QCOMPARE(out.pixelColor(88, 64), QColor(Qt::red));
    QCOMPARE(out.pixelColor(64, 36), QColor(Qt::red));
    QCOMPARE(out.pixelColor(20, 20), QColor(Qt::black));

    // A mask is laid out on the clip's own frame, not the grown one: this rectangle covers the clip's left
    // half, so that half stays and everything else, padding included, goes.
    drift::Mask mask;
    mask.shape = drift::MaskShape::Rectangle;
    mask.x = 0.25;
    mask.y = 0.5;
    mask.w = 0.5;
    mask.h = 1.0;
    padded.layer.masks = {mask};
    scene.items = {padded};
    const QImage masked = GpuCompositor::render(scene).convertToFormat(QImage::Format_RGBA8888);
    QVERIFY(masked.pixelColor(56, 64).red() > 200);
    QVERIFY(masked.pixelColor(72, 64).red() < 50);
    QVERIFY(masked.pixelColor(40, 64).red() < 50);
}

void EffectShadersTest::textEffectsAskForTheGlyphIndex()
{
    reloadEffectCatalog(m_effectRoots);
    for (const char *id : {"text.ink_reveal", "text.liquid_warp", "text.rgb_split", "text.dissolve_glow"}) {
        const EffectPresetEntry *def = effectDefForId(QString::fromLatin1(id));
        QVERIFY2(def, id);
        QVERIFY2(def->gpu.valid, id);
        QVERIFY2(def->needsGlyphIndex && def->gpu.needsGlyphIndex, id);
        QCOMPARE(def->meta.category, QStringLiteral("text"));
    }
}

QTEST_MAIN(EffectShadersTest)
#include "tst_effectshaders.moc"
