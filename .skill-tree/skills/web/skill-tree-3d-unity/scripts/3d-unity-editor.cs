#if UNITY_EDITOR
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

public static class SkillTreeSceneEdit
{
    [Serializable] class Pin { public string path, sha256; }
    [Serializable] class Placement { public string occurrence; public float[] origin, target; }
    [Serializable] class Job
    {
        public string action, occurrence, donor, destination, editor;
        public float[] origin, target;
        public Pin[] pins;
        public Placement[] placements;
        public Instance[] inventory;
        public Orientation[] oriented;
        public string[] resolve;
    }

    [Serializable] class Orientation { public string id; public float[] vectors; }
    [Serializable] class Group { public float[] bounds, apexXZ; }
    [Serializable] class Instance
    {
        public string id, role, mesh;
        public float[] bounds;
        public int vertices, tiers, perTier;
        public string[] trunks;
        public Group[] groups;
    }

    static string LocalKey(Object obj)
    {
        var key = GlobalObjectId.GetGlobalObjectIdSlow(obj);
        return key.targetObjectId + "/" + key.targetPrefabId;
    }

    static void CheckInventory(Scene scene, Instance[] inventory, Orientation[] oriented)
    {
        Require(inventory != null && inventory.Length > 0, "Review the complete world inventory");
        var rotations = oriented.ToDictionary(o => o.id);
        var all = scene.GetRootGameObjects().SelectMany(r => r.GetComponentsInChildren<Renderer>(true))
                       .ToDictionary(r => LocalKey(r));
        var centers = inventory.Where(t => t.role == "trunk").ToDictionary(t => t.id, t =>
        {
            var c = all[t.id].bounds.center;
            return new Vector2(c.x, c.z);
        });
        var trunks = new HashSet<string>(centers.Keys);
        foreach (var row in inventory)
        {
            Require(all.TryGetValue(row.id, out var renderer), "Missing or duplicate renderer " + row.id);
            all.Remove(row.id);
            var mesh = renderer is SkinnedMeshRenderer skin ? skin.sharedMesh :
                       renderer.GetComponent<MeshFilter>()?.sharedMesh;
            Require(mesh && Id(mesh) == row.mesh, "Unresolved mesh " + row.id);
            var bounds = renderer.bounds;
            if (rotations.TryGetValue(row.id, out var obb))
            {
                var collider = renderer.GetComponent<BoxCollider>();
                Require(collider && collider.enabled && collider.gameObject.activeInHierarchy &&
                        Vector3.Distance(collider.transform.TransformPoint(collider.center), bounds.center) <= .00001f,
                        "Check oriented obstacle centre " + row.id);
                for (int j = 0; j < 3; j++)
                {
                    Vector3 local = Vector3.zero;
                    local[j] = collider.size[j] / 2;
                    var actual = collider.transform.TransformVector(local);
                    Require(Vector3.Distance(actual, Point(obb.vectors.Skip(3*j).ToArray())) <= .00001f,
                            "Stale obstacle orientation " + row.id);
                }
                rotations.Remove(row.id);
            }
            if (row.role == "canopy")
            {
                Require(mesh.vertexCount == row.vertices && row.vertices > 0 &&
                        row.vertices == (long)row.tiers * row.perTier * row.trunks.Length,
                        "Check generator layout " + row.id);
                Require(renderer is MeshRenderer && mesh.isReadable && row.groups.Length == row.trunks.Length,
                        "Capture readable static canopy groups");
                var points = mesh.vertices;
                int stride = row.tiers * row.perTier;
                bounds = new Bounds(renderer.transform.TransformPoint(points[0]), Vector3.zero);
                for (int i = 0; i < row.groups.Length; ++i)
                {
                    var key = row.trunks[i];
                    Require(trunks.Remove(key), "Missing or duplicate trunk " + key);
                    var anchor = row.groups[i].apexXZ;
                    Require(anchor != null && anchor.Length == 2, "Capture canopy anchor " + key);
                    var group = new Bounds(renderer.transform.TransformPoint(points[i * stride]), Vector3.zero);
                    for (int tier = 0; tier < row.tiers; ++tier)
                    {
                        int start = i * stride + tier * row.perTier;
                        var apex = renderer.transform.TransformPoint(points[start]);
                        group.Encapsulate(apex);
                        for (int j = 1; j < row.perTier; ++j)
                        {
                            var point = renderer.transform.TransformPoint(points[start + j]);
                            group.Encapsulate(point);
                            if (point.y > apex.y) apex = point;
                        }
                        var measured = new Vector2(apex.x, apex.z);
                        Require(Vector2.Distance(measured, centers[key]) <= .00001f &&
                                centers.Values.Count(c => Vector2.Distance(measured, c) <= .00001f) == 1 &&
                                Vector2.Distance(measured, new Vector2(anchor[0], anchor[1])) <= .00001f,
                                "Mismatched canopy anchor " + key);
                    }
                    bounds.Encapsulate(group);
                    var box = row.groups[i].bounds;
                    Require(Vector3.Distance(group.min, Point(box)) <= .00001f &&
                            Vector3.Distance(group.max, Point(box.Skip(3).ToArray())) <= .00001f,
                            "Stale tree volume " + row.trunks[i]);
                }
            }
            Require(Vector3.Distance(bounds.min, Point(row.bounds)) <= .00001f &&
                    Vector3.Distance(bounds.max, Point(row.bounds.Skip(3).ToArray())) <= .00001f,
                    "Unexpected world bounds " + row.id);
        }
        Require(all.Count == 0 && rotations.Count == 0 && trunks.Count == 0,
                "Unlisted renderer, obstacle or unmatched trunk in scene");
    }

    static void Require(bool valid, string message)
    {
        if (!valid) throw new InvalidOperationException(message);
    }

    static string Hash(byte[] bytes)
    {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
    }

    static void Check(Job job)
    {
        Require(Application.isBatchMode && !EditorApplication.isPlaying && Application.unityVersion == job.editor,
                "Use the pinned isolated Editor in batch mode");
        Require(job.destination.StartsWith("Assets/") && job.destination.EndsWith(".unity") &&
                !job.destination.Contains("..") && !job.destination.Contains("\\") &&
                !File.Exists(job.destination) && !File.Exists(job.destination + ".meta"), "Select a new scene");
        foreach (var pin in job.pins)
            Require(Hash(File.ReadAllBytes(pin.path)) == pin.sha256, "Changed Unity input " + pin.path);
    }

    static Vector3 Point(float[] v) => new Vector3(v[0], v[1], v[2]);
    static string Id(Object obj) => GlobalObjectId.GetGlobalObjectIdSlow(obj).ToString();

    static GameObject ConnectedCopy(GameObject source, Scene scene)
    {
        Require(PrefabUtility.IsOutermostPrefabInstanceRoot(source), "Select a connected prefab root");
        Require(!PrefabUtility.GetAddedComponents(source).Any() && !PrefabUtility.GetRemovedComponents(source).Any()
                && !PrefabUtility.GetAddedGameObjects(source).Any() && !PrefabUtility.GetRemovedGameObjects(source).Any(),
                "Resolve structural overrides before copying");
        string path = PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(source);
        var asset = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        var copy = (GameObject)PrefabUtility.InstantiatePrefab(asset, scene);
        var overrides = PrefabUtility.GetPropertyModifications(source) ?? Array.Empty<PropertyModification>();
        foreach (var mod in overrides)
            Require(!mod.objectReference || EditorUtility.IsPersistent(mod.objectReference),
                    "Resolve scene reference overrides before copying");
        PrefabUtility.SetPropertyModifications(copy, overrides);
        copy.name = source.name + " Copy";
        return copy;
    }

    static void Resolve(Scene scene, GameObject original, GameObject replacement, string[] approved)
    {
        var pending = new HashSet<string>(approved);
        var members = new HashSet<Object>(original.GetComponentsInChildren<Component>(true));
        foreach (var t in original.GetComponentsInChildren<Transform>(true)) members.Add(t.gameObject);
        foreach (var component in scene.GetRootGameObjects().SelectMany(o => o.GetComponentsInChildren<Component>(true)))
        {
            Require(component, "Resolve missing scripts");
            if (members.Contains(component)) continue;
            using (var owner = new SerializedObject(component))
            {
                var property = owner.GetIterator();
                while (property.Next(true))
                {
                    if (property.propertyType != SerializedPropertyType.ObjectReference) continue;
                    Object old = property.objectReferenceValue;
                    if (!old || !members.Contains(old)) continue;
                    Require(pending.Remove(Id(component) + ":" + property.propertyPath), "Unapproved consumer");
                    Object next = null;
                    if (replacement)
                    {
                        if (old == original) next = replacement;
                        else
                        {
                            Require(((Component)old).gameObject == original, "Map the child reference explicitly");
                            var matches = replacement.GetComponents(old.GetType());
                            Require(matches.Length == 1, "Incompatible replacement component");
                            next = matches[0];
                        }
                    }
                    property.objectReferenceValue = next;
                }
                owner.ApplyModifiedPropertiesWithoutUndo();
            }
        }
        Require(pending.Count == 0, "Stale consumer list");
    }

    public static void Apply(string payload, string reviewedDigest)
    {
        Require(Hash(Encoding.UTF8.GetBytes(payload)) == reviewedDigest, "Refresh scene review");
        var job = JsonUtility.FromJson<Job>(payload);
        Check(job);
        var scene = EditorSceneManager.OpenScene(job.pins[0].path, OpenSceneMode.Single);
        var roots = scene.GetRootGameObjects();
        try
        {
            if (job.action == "layout")
            {
                var all = roots.SelectMany(root => root.GetComponentsInChildren<Transform>(true))
                               .ToDictionary(t => Id(t.gameObject));
                var selected = job.placements.Select(p => all[p.occurrence]).ToHashSet();
                foreach (var t in selected)
                    for (var parent = t.parent; parent; parent = parent.parent)
                        Require(!selected.Contains(parent), "Select independent hierarchies");
                foreach (var p in job.placements)
                    Require(Vector3.Distance(all[p.occurrence].position, Point(p.origin)) < .00001f, "Stale placement");
                foreach (var p in job.placements)
                {
                    var t = all[p.occurrence];
                    t.position = Point(p.target);
                    if (PrefabUtility.IsPartOfPrefabInstance(t))
                        PrefabUtility.RecordPrefabInstancePropertyModifications(t);
                    Require(Vector3.Distance(t.position, Point(p.target)) < .00001f, "Unresolved parent transform");
                }
                Check(job);
                CheckInventory(scene, job.inventory, job.oriented);
                Require(EditorSceneManager.SaveScene(scene, job.destination, true), "Cannot save layout");
                CheckInventory(EditorSceneManager.OpenScene(job.destination, OpenSceneMode.Single), job.inventory, job.oriented);
                return;
            }
            var source = roots.Single(o => Id(o) == job.occurrence);
            Require(Vector3.Distance(source.transform.position, Point(job.origin)) < .00001f, "Stale placement");
            GameObject target = null;
            switch (job.action)
            {
                case "move": target = source; break;
                case "copy": target = ConnectedCopy(source, scene); break;
                case "replace": target = ConnectedCopy(roots.Single(o => Id(o) == job.donor), scene); break;
                case "delete": break;
                default: throw new InvalidOperationException("Unsupported scene action");
            }
            if (target)
            {
                target.transform.position = Point(job.target);
                if (PrefabUtility.IsPartOfPrefabInstance(target))
                {
                    PrefabUtility.RecordPrefabInstancePropertyModifications(target.transform);
                    PrefabUtility.RecordPrefabInstancePropertyModifications(target);
                }
            }
            if (job.action == "replace" || job.action == "delete")
            {
                Resolve(scene, source, target, job.resolve);
                Object.DestroyImmediate(source);
            }
            Check(job);
            Require(EditorSceneManager.SaveScene(scene, job.destination, true), "Cannot save isolated candidate");
        }
        finally
        {
            EditorSceneManager.OpenScene(job.pins[0].path, OpenSceneMode.Single);
        }
    }
}

// Capture after animation and skin evaluation at the same instant as Camera.Render.
public static class SkillTreeProjection
{
    static string Number(float n) => n.ToString("R", System.Globalization.CultureInfo.InvariantCulture);
    public static string Point(Vector3 v) => $"[{Number(v.x)},{Number(v.y)},{Number(v.z)}]";
    public static string Rows(Matrix4x4 m)
    {
        var rows = new List<string>();
        for (int i = 0; i < 4; ++i)
            rows.Add($"[{Number(m[i,0])},{Number(m[i,1])},{Number(m[i,2])},{Number(m[i,3])}]");
        return "[" + string.Join(",", rows) + "]";
    }

    public static double PoseTime(AnimationClip clip, int tick, int firstTick, int fps)
    {
        if (!clip || !(clip.length > 0) || float.IsInfinity(clip.length) || fps <= 0 || tick < firstTick)
            throw new ArgumentException("Bind a finite clip and a valid sample interval.");
        return (tick - (double)firstTick) / (4.0 * fps) / clip.length;
    }

    // Sample after yielding a frame with animation time held, before the first camera renders.
    public static int RefreshedFrame(int evaluatedFrame, double expected, double observed)
    {
        if (Time.frameCount <= evaluatedFrame || !(Math.Abs(expected - observed) <= 0.0001))
            throw new InvalidOperationException("The evaluated pose has not reached the camera frame.");
        return Time.frameCount;
    }

    public static Vector2 SocketError(Transform socket, Transform mount, Vector3 rest, Quaternion rotation)
    {
        Vector3 expected = socket.TransformPoint(rest);
        return new Vector2(1000f * Vector3.Distance(expected, mount.position),
                           Quaternion.Angle(socket.rotation * rotation, mount.rotation));
    }

    public static Vector3 Surface(SkinnedMeshRenderer skin, int vertex)
    {
        var baked = new Mesh();
        try
        {
            skin.BakeMesh(baked, false);
            if (vertex < 0 || vertex >= baked.vertexCount)
                throw new ArgumentOutOfRangeException(nameof(vertex));
            return baked.vertices[vertex];
        }
        finally { Object.DestroyImmediate(baked); }
    }

    public static string CameraFields(Camera camera)
    {
        return "\"view\":" + Rows(camera.worldToCameraMatrix) +
               ",\"projection\":" + Rows(camera.projectionMatrix);
    }
}

// One reversible Play Mode trial on a dedicated skinned garment.
// Indices refer to the read-only mesh. Do not guess a mapping after Cloth welds a seam.
public sealed class SkillTreeClothStudy : IDisposable
{
    readonly SkinnedMeshRenderer garment;
    readonly bool updateOffscreen;
    readonly Bounds bounds;
    public Cloth Simulation { get; private set; }

    SkillTreeClothStudy(SkinnedMeshRenderer garment)
    {
        this.garment = garment;
        updateOffscreen = garment.updateWhenOffscreen;
        bounds = garment.localBounds;
    }

    public static SkillTreeClothStudy Begin(Transform actor, SkinnedMeshRenderer garment, bool separate, bool fitted,
        int[] pinned, int[] free, float[] maxDistances, CapsuleCollider[] body)
    {
        if (!Application.isPlaying || !actor || !separate || fitted || !garment || !garment.enabled ||
            garment.transform == actor || !garment.transform.IsChildOf(actor) ||
            !garment.gameObject.activeInHierarchy || EditorUtility.IsPersistent(garment) ||
            garment.GetComponents<Renderer>().Length != 1 || garment.GetComponent<Cloth>())
            throw new InvalidOperationException("Select an active, separate, unfitted skinned garment without Cloth in Play Mode.");

        var mesh = garment.sharedMesh;
        if (!mesh || !mesh.isReadable || mesh.vertexCount < 3 || !garment.rootBone ||
            !garment.rootBone.IsChildOf(actor) || garment.bones.Length == 0 ||
            garment.bones.Length != mesh.bindposes.Length ||
            garment.bones.Any(bone => !bone || !bone.IsChildOf(actor)))
            throw new InvalidOperationException("Use a readable garment bound to the current character.");
        if (body == null || body.Length == 0 || body.Distinct().Count() != body.Length ||
            body.Any(c => !c || !c.enabled || !c.gameObject.activeInHierarchy ||
                !c.transform.IsChildOf(actor) || c.transform.IsChildOf(garment.transform) ||
                !(c.radius > 0) || !(c.height > 0)))
            throw new ArgumentException("Supply distinct, active body capsules on the same character.", nameof(body));

        int count = mesh.vertexCount;
        if (maxDistances == null || maxDistances.Length != count || pinned == null || free == null ||
            pinned.Length == 0 || free.Length == 0 || pinned.Length + free.Length != count)
            throw new ArgumentException("Supply a distance per vertex and complete pinned and free zones.");
        var seen = new bool[count];
        var coefficients = new ClothSkinningCoefficient[count];
        void Zone(int[] indices, bool fixedEdge)
        {
            foreach (int i in indices)
            {
                if (i < 0 || i >= count || seen[i])
                    throw new ArgumentException("Each garment vertex must occur exactly once.");
                float distance = maxDistances[i];
                if (float.IsNaN(distance) || float.IsInfinity(distance) ||
                    (fixedEdge ? distance != 0f : distance <= 0f))
                    throw new ArgumentException("Use zero for pinned and finite positive metres for free vertices.");
                seen[i] = true;
                coefficients[i].maxDistance = distance;
                coefficients[i].collisionSphereDistance = float.MaxValue;
            }
        }
        Zone(pinned, true);
        Zone(free, false);

        var trial = new SkillTreeClothStudy(garment);
        try
        {
            var cloth = trial.Simulation = garment.gameObject.AddComponent<Cloth>();
            if (!cloth || cloth.coefficients.Length != count)
                throw new InvalidOperationException("Cloth particles do not match the garment vertex count.");
            cloth.coefficients = coefficients;
            cloth.capsuleColliders = body;
            cloth.useGravity = true;
            cloth.useTethers = true;
            cloth.enableContinuousCollision = true;
            cloth.damping = .28f;
            cloth.stretchingStiffness = 1f;
            cloth.bendingStiffness = .22f;
            cloth.clothSolverFrequency = 120f;
            var applied = cloth.coefficients;
            if (applied.Length != count || !cloth.capsuleColliders.SequenceEqual(body) ||
                applied.Where((c, i) => c.maxDistance != maxDistances[i]).Any())
                throw new InvalidOperationException("Cloth failed to retain the planned constraints or body capsules.");
            return trial;
        }
        catch
        {
            trial.Restore();
            throw;
        }
    }

    public static void WorldCapsule(CapsuleCollider body, out Vector3 a, out Vector3 b, out float radius)
    {
        if (!body || !body.enabled || !body.gameObject.activeInHierarchy)
            throw new InvalidOperationException("Missing active body capsule.");
        var t = body.transform;
        int axis = body.direction;
        var scale = t.lossyScale;
        var direction = t.rotation * (axis == 0 ? Vector3.right : axis == 1 ? Vector3.up : Vector3.forward);
        radius = body.radius * Mathf.Max(Mathf.Abs(scale[(axis + 1) % 3]), Mathf.Abs(scale[(axis + 2) % 3]));
        var extent = direction * Mathf.Max(0, .5f * body.height * Mathf.Abs(scale[axis]) - radius);
        Vector3 center = t.TransformPoint(body.center);
        a = center - extent;
        b = center + extent;
    }

    public void Restore()
    {
        if (!Simulation) return;
        Simulation.enabled = false;
        Object.DestroyImmediate(Simulation);
        Simulation = null;
        if (garment)
        {
            garment.updateWhenOffscreen = updateOffscreen;
            garment.localBounds = bounds;
        }
    }

    public void Dispose() => Restore();
}
#endif
