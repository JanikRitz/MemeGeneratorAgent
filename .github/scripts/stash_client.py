import base64
import io
import mimetypes
import sys
from pathlib import Path
from typing import Any, List, Dict, Optional

import requests
from gql import Client, gql
from gql.transport.requests import RequestsHTTPTransport
from PIL import Image


def _pick_preferred_file_path(files: List[Dict[str, Any]]) -> str:
  """Choose the most likely original local media file from a Stash file list."""
  if not files:
    return ""

  preferred_suffixes = {
    ".gif": 0,
    ".png": 1,
    ".jpg": 2,
    ".jpeg": 3,
    ".webp": 4,
    ".mp4": 10,
    ".mov": 11,
    ".mkv": 12,
    ".webm": 13,
    ".avi": 14,
  }

  def sort_key(entry: Dict[str, Any]) -> tuple[int, int, int, str]:
    path_value = str(entry.get("path") or "")
    path = Path(path_value)
    suffix_rank = preferred_suffixes.get(path.suffix.lower(), 50)
    size_value = entry.get("size")
    size_rank = -int(size_value) if isinstance(size_value, (int, float)) else 0
    depth_rank = len(path.parts)
    return suffix_rank, size_rank, depth_rank, path_value.lower()

  chosen = sorted(files, key=sort_key)[0]
  return str(chosen.get("path") or "")


def _normalize_visual_files(visual_files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
  """Normalize Stash visual file unions into path-bearing file dicts."""
  rows: List[Dict[str, Any]] = []
  for entry in visual_files or []:
    path_value = str(entry.get("path") or "")
    if not path_value:
      continue

    normalized = dict(entry)
    normalized["path"] = path_value
    rows.append(normalized)
  return rows

class StashClient:
    def __init__(self, endpoint: str = "http://localhost:9999/graphql", api_key: Optional[str] = None):
        """
        Initializes the Stash GraphQL client.
        Default Stash endpoint is http://localhost:9999/graphql
        """
        headers = {}
        if api_key:
            headers["ApiKey"] = api_key  # Stash uses 'ApiKey' header if security is enabled
        self.headers = headers

        self.transport = RequestsHTTPTransport(
            url=endpoint,
            headers=headers,
            verify=True,
            retries=3
        )
        # Disable schema introspection fetch to avoid startup failures on imperfect server schemas.
        self.client = Client(transport=self.transport, fetch_schema_from_transport=False)

    def get_scene_path(self, scene_id: Any) -> str:
        """
        Retrieves the primary local file path for a given scene ID.
        """
        query = gql(
            """
            query FindScenePath($id: ID!) {
              findScene(id: $id) {
                files {
                  path
                }
              }
            }
            """
        )
        result = self.client.execute(query, variable_values={"id": str(scene_id)})
        scene = result.get("findScene")
        if scene and scene.get("files"):
          return _pick_preferred_file_path(scene["files"])
        return ""

    def get_scene_markers(self, scene_id: Any) -> List[Dict[str, Any]]:
        """
        Retrieves all markers associated with a scene.
        """
        query = gql(
            """
            query FindSceneMarkers($id: ID!) {
              findScene(id: $id) {
                scene_markers {
                  id
                  title
                  seconds
                  end_seconds
                  primary_tag {
                    id
                    name
                  }
                }
              }
            }
            """
        )
        result = self.client.execute(query, variable_values={"id": str(scene_id)})
        scene = result.get("findScene")
        if scene and "scene_markers" in scene:
            return scene["scene_markers"]
        return []

    def resolve_marker_time(
        self,
        scene_id: Any,
        marker_id: Optional[Any] = None,
        marker_title: Optional[str] = None,
        time_value: str = "start",
        default_duration_sec: Optional[float] = None,
    ) -> float:
        """
        Finds a marker inside a scene by ID or title and resolves its timestamp.
        time_value options: 'start' (default) or 'end'.
        If 'end' is chosen but no end_seconds exists, it falls back to start + default_duration_sec (or 0.0).
        """
        markers = self.get_scene_markers(scene_id)
        target_marker = None

        # 1. Match the marker
        if marker_id is not None:
            target_marker = next((m for m in markers if str(m.get("id")) == str(marker_id)), None)
        elif marker_title is not None:
            target_marker = next((m for m in markers if m.get("title", "").lower() == marker_title.lower()), None)

        if not target_marker:
            return 0.0

        # 2. Resolve the timestamp
        start_time = float(target_marker.get("seconds", 0.0))
        
        if time_value.lower() == "end":
            end_time = target_marker.get("end_seconds")
            if end_time is not None:
                return float(end_time)
            elif default_duration_sec is not None:
                return start_time + float(default_duration_sec)
            
        return start_time

    def get_image_path(self, image_id: Any) -> str:
        """
        Retrieves the primary local file path for a given image ID.
        """
        query = gql(
            """
            query FindImagePath($id: ID!) {
              findImage(id: $id) {
                visual_files {
                  __typename
                  ... on ImageFile {
                    path
                    size
                    width
                    height
                  }
                  ... on VideoFile {
                    path
                    size
                    width
                    height
                    duration
                    frame_rate
                    video_codec
                    audio_codec
                  }
                }
              }
            }
            """
        )
        result = self.client.execute(query, variable_values={"id": str(image_id)})
        image = result.get("findImage")
        visual_files = _normalize_visual_files((image or {}).get("visual_files") or [])
        if visual_files:
          return _pick_preferred_file_path(visual_files)
        return ""

    def get_performer_card(self, performer_id: Any) -> Dict[str, Any]:
        """Return a performer's id, name and image URL; the URL is None without a picture."""
        query = gql(
            """
            query FindPerformerCard($id: ID!) {
              findPerformer(id: $id) { id name image_path }
            }
            """
        )
        performer = self.client.execute(query, variable_values={"id": str(performer_id)}).get("findPerformer")
        if not performer:
            raise ValueError(f"Stash performer {performer_id} was not found")
        # Stash serves a placeholder drawing for performers without a picture.
        if "default=true" in (performer.get("image_path") or ""):
            performer["image_path"] = None
        return performer

    def download_performer_image(self, performer_id: Any, directory: Path) -> str:
        """Save a performer's picture, which Stash keeps in its database, as a local file."""
        performer = self.get_performer_card(performer_id)
        if not performer["image_path"]:
            raise ValueError(f"Stash performer {performer['name']!r} has no image")
        response = requests.get(performer["image_path"], headers=self.headers, timeout=30)
        response.raise_for_status()
        with Image.open(io.BytesIO(response.content)) as image:
            suffix = (image.format or "png").lower()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"performer-{performer['id']}.{suffix}"
        path.write_bytes(response.content)
        return str(path)

    def get_group_cover_info(self, group_id: Any) -> Dict[str, Any]:
        """Return a group's synopsis and the performers of its scenes, in scene order."""
        query = gql(
            """
            query FindGroupCoverInfo($id: ID!) {
              findGroup(id: $id) {
                id
                name
                synopsis
                scenes { performers { id name } }
              }
            }
            """
        )
        group = self.client.execute(query, variable_values={"id": str(group_id)}).get("findGroup")
        if not group:
            raise ValueError(f"Stash group {group_id} was not found")
        performers = {entry["id"]: entry for scene in group.get("scenes") or [] for entry in scene.get("performers") or []}
        return {
            "id": group["id"], "name": group["name"],
            "synopsis": (group.get("synopsis") or "").strip(), "performers": list(performers.values()),
        }

    def update_group_images(self, group_id: Any, front: Optional[Path] = None, back: Optional[Path] = None) -> None:
        """Replace a group's front and/or back image; a side left out keeps its current image."""
        values: Dict[str, Any] = {"id": str(group_id)}
        for field, path in (("front_image", front), ("back_image", back)):
            if path is not None:
                mime = mimetypes.guess_type(path.name)[0] or "image/png"
                values[field] = f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"
        mutation = gql("mutation UpdateGroupImages($input: GroupUpdateInput!) { groupUpdate(input: $input) { id } }")
        if not self.client.execute(mutation, variable_values={"input": values}).get("groupUpdate"):
            raise ValueError(f"Stash did not update group {group_id}")

    def get_scene_bundle(self, scene_id: Any) -> Dict[str, Any]:
        """
        Retrieves a complete data bundle for a scene, matching relationships.
        """
        query = gql(
            """
            query GetSceneBundle($id: ID!) {
              findScene(id: $id) {
                id
                title
                details
                date
                rating100
                files {
                  path
                }
                performers {
                  name
                }
                tags {
                  name
                }
                studio {
                  id
                  name
                }
                scene_markers {
                  id
                  title
                  seconds
                  end_seconds
                  primary_tag {
                    name
                  }
                }
              }
            }
            """
        )
        result = self.client.execute(query, variable_values={"id": str(scene_id)})
        scene = result.get("findScene")
        if not scene:
            return {}
        scene["files"] = [f["path"] for f in scene.get("files") or []]
        scene["performers"] = [p["name"] for p in scene.get("performers") or []]
        scene["tags"] = [t["name"] for t in scene.get("tags") or []]
        if scene["studio"]: scene["studio"] = scene["studio"]["name"]
        scene["scene_markers"] = [
            {
                "id": m["id"],
                "title": m.get("title"),
                # "seconds": m.get("seconds"),
                # "end_seconds": m.get("end_seconds"),
                "primary_tag": (m.get("primary_tag") or {}).get("name"),
            }
            for m in scene.get("scene_markers") or []
        ]
        return scene

    def get_image_bundle(self, image_id: Any) -> Dict[str, Any]:
        """
        Retrieves a complete data bundle for an image.
        """
        query = gql(
            """
            query GetImageBundle($id: ID!) {
              findImage(id: $id) {
                id
                title
                rating100
                date
                organized
                paths {
                  thumbnail
                  preview
                  image
                }
                visual_files {
                  __typename
                  ... on ImageFile {
                    id
                    path
                    size
                    width
                    height
                  }
                  ... on VideoFile {
                    id
                    path
                    size
                    width
                    height
                    duration
                    frame_rate
                    video_codec
                    audio_codec
                  }
                }
                performers {
                  id
                  name
                }
                tags {
                  id
                  name
                }
                studio {
                  id
                  name
                }
              }
            }
            """
        )
        result = self.client.execute(query, variable_values={"id": str(image_id)})
        image = result.get("findImage") or {}
        image["files"] = _normalize_visual_files(image.get("visual_files") or [])
        return image

    def get_performer_bundle(self, performer_id: Any) -> Dict[str, Any]:
        """
        Retrieves a complete profile bundle for a performer.
        """
        query = gql(
            """
            query GetPerformerBundle($id: ID!) {
              findPerformer(id: $id) {
                id
                name
                disambiguation
                gender
                birthdate
                ethnicity
                country
                eye_color
                hair_color
                height_cm
                measurements
                fake_tits
                career_length_start
                career_length_end
                details
                rating100
                tags {
                  id
                  name
                }
              }
            }
            """
        )
        result = self.client.execute(query, variable_values={"id": str(performer_id)})
        return result.get("findPerformer") or {}

    def find_stash_performer(self, name: str, per_page: int = 25) -> Dict[str, Any]:
        """
      Finds performers by name and returns the first performer as a flat dict.
        """
        query = gql(
            """
            query FindPerformersByName($name: String!, $per_page: Int!) {
              findPerformers(
                performer_filter: { name: { value: $name, modifier: EQUALS } }
                filter: { per_page: $per_page }
              ) {
                count
                performers {
                  id
                  name
                  disambiguation
                  gender
                  ethnicity
                  country
                  rating100
                  height_cm
                  weight
                  eye_color
                  hair_color
                  tattoos
                  piercings
                  tags {name}
                  
                }
              }
            }
            """
        )
        result = self.client.execute(
            query,
            variable_values={"name": name, "per_page": int(per_page)},
        )
        performers = (result.get("findPerformers") or {}).get("performers") or []
        if not performers:
          return {}

        performer = dict(performers[0])
        # Flatten tags from [{"name": "..."}] to ["..."] for easier downstream use.
        performer["tags"] = [
          tag.get("name") if isinstance(tag, dict) else str(tag)
          for tag in performer.get("tags") or []
        ]
        return performer

    def find_tag_ids_by_names(self, names: List[str]) -> List[str]:
        """
        Resolves a list of tag names to their Stash IDs.
        Queries each name individually with an EQUALS filter and returns the first match per name.
        """
        query = gql(
            """
            query FindTagByName($name: String!) {
              findTags(
                tag_filter: { name: { value: $name, modifier: EQUALS } }
                filter: { per_page: 1 }
              ) {
                tags {
                  id
                }
              }
            }
            """
        )
        ids: List[str] = []
        for name in names:
            result = self.client.execute(query, variable_values={"name": name})
            tags = (result.get("findTags") or {}).get("tags") or []
            if tags:
                ids.append(str(tags[0]["id"]))
        return ids

    def find_performer_ids_by_names(self, names: List[str]) -> List[str]:
        """
        Resolves a list of performer names to their Stash IDs.
        Queries each name individually with an EQUALS filter and returns the first match per name.
        """
        query = gql(
            """
            query FindPerformerIdByName($name: String!) {
              findPerformers(
                performer_filter: { name: { value: $name, modifier: EQUALS } }
                filter: { per_page: 1 }
              ) {
                performers {
                  id
                }
              }
            }
            """
        )
        ids: List[str] = []
        for name in names:
            result = self.client.execute(query, variable_values={"name": name})
            performers = (result.get("findPerformers") or {}).get("performers") or []
            if performers:
                ids.append(str(performers[0]["id"]))
        return ids

    def find_stash_scenes(
        self,
        title: Optional[str] = None,
        path: Optional[str] = None,
        include_tags: Optional[List[str]] = None,
        exclude_tags: Optional[List[str]] = None,
        performers: Optional[List[str]] = None,
        per_page: int = 5,
        page: int = 1,
    ) -> List[Dict[str, Any]]:
        """
        Finds scenes using a single GraphQL query with proper SceneFilterType fields.

        - title / path use StringCriterionInput (INCLUDES).
        - include_tags / exclude_tags are resolved to IDs and applied via
          HierarchicalMultiCriterionInput (INCLUDES_ALL / NOT … INCLUDES).
        - performers are resolved to IDs and applied via MultiCriterionInput (INCLUDES_ALL).

        Returns a list of {"id": ..., "title": ...}.
        """
        query = gql(
            """
            query FindScenesByFilter($scene_filter: SceneFilterType!, $filter: FindFilterType!) {
              findScenes(
                scene_filter: $scene_filter
                filter: $filter
              ) {
                scenes {
                  id
                  title
                }
              }
            }
            """
        )

        def _normalized_list(items: Optional[List[str]]) -> List[str]:
            return [item.strip() for item in (items or []) if item and item.strip()]

        include_tag_names = _normalized_list(include_tags)
        exclude_tag_names = _normalized_list(exclude_tags)
        performer_names = _normalized_list(performers)

        include_tag_ids = self.find_tag_ids_by_names(include_tag_names)
        exclude_tag_ids = self.find_tag_ids_by_names(exclude_tag_names)
        performer_ids = self.find_performer_ids_by_names(performer_names)

        scene_filter: Dict[str, Any] = {}

        if title and title.strip():
            scene_filter["title"] = {"value": title.strip(), "modifier": "INCLUDES"}

        if path and path.strip():
            scene_filter["path"] = {"value": path.strip(), "modifier": "INCLUDES"}

        if include_tag_ids:
            scene_filter["tags"] = {
                "value": include_tag_ids,
                "modifier": "INCLUDES_ALL",
            }

        if exclude_tag_ids:
            scene_filter["NOT"] = {
                "tags": {
                    "value": exclude_tag_ids,
                    "modifier": "INCLUDES",
                }
            }

        if performer_ids:
            scene_filter["performers"] = {
                "value": performer_ids,
                "modifier": "INCLUDES_ALL",
            }

        result = self.client.execute(
            query,
            variable_values={
                "scene_filter": scene_filter,
                "filter": {"per_page": int(per_page), "page": int(page)},
            },
        )
        scenes = (result.get("findScenes") or {}).get("scenes") or []
        rows = [{"id": s.get("id"), "title": s.get("title") or ""} for s in scenes]
        rows.sort(key=lambda row: (str(row.get("title") or "").lower(), str(row.get("id") or "")))
        return rows
