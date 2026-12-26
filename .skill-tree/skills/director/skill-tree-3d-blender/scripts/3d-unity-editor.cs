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
        public string[] resolve;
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
                Require(EditorSceneManager.SaveScene(scene, job.destination, true), "Cannot save layout");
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
#endif
